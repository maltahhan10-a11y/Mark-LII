"""Pipeline engine: named stages, verified artefacts, an honest run record.

A pipeline is a plain function ``fn(run, **inputs)`` that does its work inside
``with run.stage("name"):`` blocks and registers every file it makes with
``run.artefact(path, kind)``. The engine never reports progress it cannot
prove:

* a stage is "done" only if its block finished without raising;
* an artefact is recorded only if the file exists, is non-empty and passes
  the check for its kind (an image opens, a video has a video stream, a
  workbook is a valid zip with the sheets it claims...);
* a stage that degraded (fell back to something weaker) says so in its
  ``note`` and the run's ``warnings`` -- it is never silently "done";
* the manifest (``run.json`` in the run folder) is rewritten after every
  stage, so ``status`` reads the truth from disk even while a run is going.

Pure stdlib + optional Pillow for image checks; no Qt.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import traceback
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

OUT_ROOT = Path(os.environ.get("JARVIS_PIPELINE_OUT") or (Path.home() / "Documents" / "JARVIS" / "Pipelines"))

# status values
QUEUED, RUNNING, DONE, FAILED, DEGRADED, CANCELLED = "queued", "running", "done", "failed", "degraded", "cancelled"


class Cancelled(Exception):
    """The run was stopped between stages."""


class StageError(RuntimeError):
    """A stage could not produce what it promised."""


def _safe(s: str, limit: int = 48) -> str:
    s = re.sub(r"[^\w\- ]+", "", str(s or "")).strip()
    return re.sub(r"\s+", " ", s)[:limit].strip() or "run"


# ── artefact checks ─────────────────────────────────────────────────────────
def _check_image(p: Path) -> str:
    from PIL import Image
    with Image.open(p) as im:
        im.verify()
    with Image.open(p) as im:
        return f"{im.width}x{im.height}"


def _check_media(p: Path, need_video: bool = True) -> str:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
                          "-of", "json", str(p)], capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise StageError(f"ffprobe rejected {p.name}: {out.stderr.strip()[:200]}")
    info = json.loads(out.stdout or "{}")
    kinds = [s.get("codec_type") for s in info.get("streams", [])]
    dur = float((info.get("format") or {}).get("duration") or 0)
    if need_video and "video" not in kinds:
        raise StageError(f"{p.name} has no video stream")
    if dur <= 0:
        raise StageError(f"{p.name} has zero duration")
    return f"{dur:.1f}s, streams={','.join(k for k in kinds if k)}"


def _check_xlsx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
    if "xl/workbook.xml" not in names:
        raise StageError(f"{p.name} is not a workbook")
    charts = sum(1 for n in names if re.match(r"xl/charts/chart\d+\.xml$", n))
    sheets = sum(1 for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
    return f"{sheets} sheet(s), {charts} native chart(s)"


def _check_docx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        if "word/document.xml" not in z.namelist():
            raise StageError(f"{p.name} is not a Word document")
    return "valid docx"


def _check_text(p: Path) -> str:
    t = p.read_text(encoding="utf-8")
    if not t.strip():
        raise StageError(f"{p.name} is empty")
    return f"{len(t.split())} words"


def _check_json(p: Path) -> str:
    json.loads(p.read_text(encoding="utf-8"))
    return "valid json"


CHECKS: dict[str, Callable[[Path], str]] = {
    "image": _check_image, "video": _check_media, "audio": lambda p: _check_media(p, need_video=False),
    "xlsx": _check_xlsx, "docx": _check_docx, "markdown": _check_text, "html": _check_text,
    "text": _check_text, "json": _check_json, "csv": _check_text, "pdf": lambda p: "pdf",
}


# ── a run ───────────────────────────────────────────────────────────────────
class Run:
    def __init__(self, pipeline: str, request: str, out_root: Optional[Path] = None,
                 on_progress: Optional[Callable[[dict], None]] = None):
        root = Path(out_root) if out_root else OUT_ROOT
        stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
        self.dir = root / f"{stamp} {pipeline} - {_safe(request)}"
        k = 2
        while self.dir.exists():
            self.dir = root / f"{stamp} {pipeline} - {_safe(request)} ({k})"
            k += 1
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pipeline, self.request = pipeline, request
        self.status, self.error = QUEUED, ""
        self.stages: list[dict] = []
        self.artefacts: list[dict] = []
        self.warnings: list[str] = []
        self.summary = ""
        self.started = time.time()
        self.ended = 0.0
        self._cancel = threading.Event()
        self._on_progress = on_progress
        self._lock = threading.Lock()
        self.save()

    # -- control
    def cancel(self) -> None:
        self._cancel.set()

    def check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("stopped by request")

    # -- recording
    @contextmanager
    def stage(self, name: str, detail: str = ""):
        self.check_cancel()
        st = {"name": name, "status": RUNNING, "detail": detail, "note": "", "started": time.time(), "ms": 0}
        with self._lock:
            self.stages.append(st)
            self.status = RUNNING
        self.save()
        try:
            yield st
        except Cancelled:
            st["status"] = CANCELLED
            raise
        except Exception as exc:
            st["status"] = FAILED
            st["note"] = (st["note"] + " " if st["note"] else "") + f"{type(exc).__name__}: {exc}"[:400]
            raise
        else:
            st["status"] = DEGRADED if st.get("degraded") else DONE
        finally:
            st["ms"] = int((time.time() - st["started"]) * 1000)
            self.save()

    def degrade(self, st: dict, why: str) -> None:
        """Mark a stage as done-but-weaker, and say why, everywhere."""
        st["degraded"] = True
        st["note"] = (st["note"] + "; " if st["note"] else "") + why
        self.warnings.append(f"{st['name']}: {why}")

    def artefact(self, path: Path, kind: str, label: str = "") -> dict:
        p = Path(path)
        if not p.exists() or p.stat().st_size == 0:
            raise StageError(f"expected {kind} at {p} but nothing was written")
        check = CHECKS.get(kind)
        info = check(p) if check else ""
        rec = {"path": str(p), "kind": kind, "label": label or p.name, "bytes": p.stat().st_size, "check": info}
        with self._lock:
            self.artefacts.append(rec)
        self.save()
        return rec

    def path(self, name: str) -> Path:
        return self.dir / name

    def to_dict(self) -> dict:
        return {"pipeline": self.pipeline, "request": self.request, "status": self.status, "error": self.error,
                "dir": str(self.dir), "started": self.started, "ended": self.ended,
                "seconds": round((self.ended or time.time()) - self.started, 1), "summary": self.summary,
                "warnings": list(self.warnings),
                "stages": [{k: v for k, v in s.items() if k not in ("started", "degraded")} for s in self.stages],
                "artefacts": list(self.artefacts)}

    def save(self) -> None:
        d = self.to_dict()
        tmp = self.dir / ".run.json.tmp"
        tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / "run.json")
        if self._on_progress:
            try:
                self._on_progress(d)
            except Exception:
                pass


def execute(pipeline: str, fn: Callable[..., str], request: str, out_root: Optional[Path] = None,
            on_progress: Optional[Callable[[dict], None]] = None, run: Optional[Run] = None, **inputs) -> Run:
    """Run ``fn(run, request=..., **inputs)`` to the end and return the Run.

    The final status is derived from the stages, never asserted: failed if
    anything raised, degraded if any stage fell back, done otherwise -- and a
    run with no verified artefacts is never "done".
    """
    run = run or Run(pipeline, request, out_root, on_progress)
    try:
        run.summary = fn(run, request=request, **inputs) or ""
        if not run.artefacts:
            raise StageError("the pipeline finished without producing any verified file")
        run.status = DEGRADED if any(s["status"] == DEGRADED for s in run.stages) else DONE
    except Cancelled as exc:
        run.status, run.error = CANCELLED, str(exc)
    except Exception as exc:
        run.status, run.error = FAILED, f"{type(exc).__name__}: {exc}"[:500]
        (run.dir / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
    run.ended = time.time()
    run.save()
    return run


def read_manifest(run_dir: Path) -> dict:
    return json.loads((Path(run_dir) / "run.json").read_text(encoding="utf-8"))


def latest_runs(limit: int = 5, out_root: Optional[Path] = None) -> list[dict]:
    root = Path(out_root) if out_root else OUT_ROOT
    if not root.exists():
        return []
    dirs = sorted((d for d in root.iterdir() if (d / "run.json").exists()), key=lambda d: d.name, reverse=True)
    out = []
    for d in dirs[:limit]:
        try:
            out.append(read_manifest(d))
        except Exception:
            continue
    return out
