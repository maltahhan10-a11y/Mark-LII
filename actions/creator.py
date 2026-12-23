"""Make things and change them: documents, spreadsheets, decks, images.

The file tools move and read what is already there. This is the other half:
"write me a report on X", "make a spreadsheet of the team", "draw me a
poster for the launch", "add a paragraph to my essay". Every result names
exactly where the file went, in a form the user can find again
(~/Documents/JARVIS/Launch Poster.png), and opens it so they see it.

Formats: .docx .xlsx .pptx .md .txt for documents; .png for images. Text
that the model has not supplied is drafted from a brief by the text model,
so "create a two-page report on tidal power" works with no content given.
Edits are find/replace or append, and are undoable.
"""
from __future__ import annotations

import base64
import io
import re
from datetime import datetime
from pathlib import Path

from core import models
from core.undo import push_undo

DOC_DIR = Path.home() / "Documents" / "JARVIS"
IMG_DIR = Path.home() / "Pictures" / "JARVIS"

_EXT = {"word": "docx", "doc": "docx", "text": "txt", "markdown": "md",
        "excel": "xlsx", "spreadsheet": "xlsx", "sheet": "xlsx",
        "powerpoint": "pptx", "slides": "pptx", "deck": "pptx", "presentation": "pptx"}


def _pretty(p: Path) -> str:
    try:
        return "~/" + p.resolve().relative_to(Path.home().resolve()).as_posix()
    except Exception:
        return str(p)


def _safe_name(title: str, ext: str) -> str:
    stem = re.sub(r"[^\w\s\-().]", "", title or "").strip() or f"JARVIS {datetime.now():%Y-%m-%d %H%M}"
    stem = re.sub(r"\s+", " ", stem)[:80]
    return f"{stem}.{ext}"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 200):
        alt = path.with_name(f"{path.stem} {i}{path.suffix}")
        if not alt.exists():
            return alt
    return path


def _where(folder: str, default: Path) -> Path:
    from actions.file_controller import _resolve_path
    target = _resolve_path(folder) if folder else default
    target.mkdir(parents=True, exist_ok=True)
    return target


def _open(path: Path) -> None:
    from actions.file_controller import _open_with_system
    _open_with_system(path)


# ── drafting ────────────────────────────────────────────────────────────────

def _draft(brief: str, kind: str, title: str) -> str:
    """Body text from a brief, in a shape that suits the format."""
    shape = {
        "xlsx": ("Reply with CSV only: a header row then data rows. No prose, "
                 "no code fences."),
        "pptx": ("Reply as slides. Each slide starts with a line '# Title' "
                 "followed by 3-5 bullet lines starting with '- '. 5-8 slides."),
    }.get(kind, "Reply with the document body in Markdown: headings with '#', "
                "paragraphs, bullet lists where natural. No preamble.")
    prompt = (f"Write the content for a {kind} file titled '{title}'.\n"
              f"Brief: {brief}\n{shape}")
    try:
        r = models.call("text", prompt)
        text = (getattr(r, "text", "") or "").strip()
        return re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    except Exception as exc:
        raise RuntimeError(f"drafting failed: {exc}")


# ── writers ──────────────────────────────────────────────────────────────────

def _write_docx(path: Path, title: str, body: str) -> None:
    import docx
    d = docx.Document()
    if title:
        d.add_heading(title, 0)
    for line in body.splitlines():
        s = line.rstrip()
        if not s:
            continue
        m = re.match(r"^(#{1,6})\s+(.*)", s)
        if m:
            d.add_heading(m.group(2).strip(), min(len(m.group(1)), 4))
        elif re.match(r"^\s*[-*•]\s+", s):
            d.add_paragraph(re.sub(r"^\s*[-*•]\s+", "", s), style="List Bullet")
        elif re.match(r"^\s*\d+[.)]\s+", s):
            d.add_paragraph(re.sub(r"^\s*\d+[.)]\s+", "", s), style="List Number")
        else:
            d.add_paragraph(s)
    d.save(str(path))


def _write_xlsx(path: Path, title: str, body: str) -> None:
    import csv

    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = (title or "Sheet1")[:31]
    rows = list(csv.reader(io.StringIO(body)))
    for r in rows:
        ws.append([_num(c) for c in r])
    if rows:
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col) + 2
            ws.column_dimensions[col[0].column_letter].width = min(width, 48)
    wb.save(str(path))


def _num(cell: str):
    s = cell.strip()
    try:
        return int(s) if re.fullmatch(r"-?\d+", s) else float(s) if re.fullmatch(r"-?\d+\.\d+", s) else s
    except Exception:
        return s


def _write_pptx(path: Path, title: str, body: str) -> None:
    from pptx import Presentation
    from pptx.util import Pt
    prs = Presentation()
    slides = []
    for line in body.splitlines():
        s = line.rstrip()
        if not s:
            continue
        m = re.match(r"^#{1,3}\s+(.*)", s)
        if m:
            slides.append([m.group(1).strip(), []])
        elif slides:
            slides[-1][1].append(re.sub(r"^\s*[-*•]\s+", "", s))
        else:
            slides.append([s, []])
    if title:
        first = prs.slides.add_slide(prs.slide_layouts[0])
        first.shapes.title.text = title
        if len(first.placeholders) > 1:
            first.placeholders[1].text = f"{datetime.now():%d %B %Y}"
    for heading, bullets in slides:
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.text = heading
        tf = sl.placeholders[1].text_frame
        tf.clear()
        for i, b in enumerate(bullets):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            para.text = b
            para.font.size = Pt(20)
    prs.save(str(path))


def _write_text(path: Path, title: str, body: str, md: bool) -> None:
    head = f"# {title}\n\n" if (title and md) else (f"{title}\n{'=' * len(title)}\n\n" if title else "")
    path.write_text(head + body.rstrip() + "\n", encoding="utf-8")


# ── public actions ───────────────────────────────────────────────────────────

def create_document(kind: str = "docx", title: str = "", content: str = "",
                    brief: str = "", folder: str = "", open_after: bool = True) -> str:
    kind = (kind or "docx").strip().lower().lstrip(".")
    kind = _EXT.get(kind, kind)
    if kind not in ("docx", "txt", "md", "xlsx", "pptx"):
        return f"I can make docx, txt, md, xlsx or pptx — not '{kind}'."
    title = (title or "").strip()
    body = (content or "").strip()
    if not body:
        if not brief:
            return "Tell me what should go in it — the text itself, or a brief to write from."
        body = _draft(brief, kind, title or brief[:60])
    if not title:
        title = (brief or body.splitlines()[0])[:60].strip("# ").strip()
    # The drafter usually opens with the title as a heading; the writers add
    # the title themselves, so that line would appear twice.
    first = body.splitlines()[0].strip().lstrip("#").strip().lower() if body else ""
    if first and first == title.lower():
        body = "\n".join(body.splitlines()[1:]).lstrip("\n")

    target = _unique(_where(folder, DOC_DIR) / _safe_name(title, kind))
    try:
        if kind == "docx":
            _write_docx(target, title, body)
        elif kind == "xlsx":
            _write_xlsx(target, title, body)
        elif kind == "pptx":
            _write_pptx(target, title, body)
        else:
            _write_text(target, title, body, md=(kind == "md"))
    except Exception as exc:
        return f"I couldn't write the {kind}: {exc}"

    push_undo(f"created {target.name}", _undo_delete(target))
    if open_after:
        _open(target)
    words = len(body.split())
    return (f"Created {target.name} ({words} words) — saved at {_pretty(target)}"
            + (" and opened it." if open_after else "."))


def create_image(prompt: str, title: str = "", folder: str = "",
                 open_after: bool = True) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        return "Describe the image you want."
    try:
        r = models.call("image", prompt,
                        config_overrides={"response_modalities": ["IMAGE", "TEXT"]})
    except Exception as exc:
        text = str(exc)
        if "quota" in text.lower():
            return ("I can't make images right now — today's image-generation quota is used "
                    "up on every key. It resets daily; I can still write documents.")
        return f"Image generation failed: {text.splitlines()[0][:160]}"
    data = None
    for cand in getattr(r, "candidates", None) or []:
        for part in getattr(getattr(cand, "content", None), "parts", None) or []:
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                data = inline.data
                break
        if data:
            break
    if not data:
        return "The model answered but sent no picture. Try describing it differently."
    if isinstance(data, str):
        data = base64.b64decode(data)
    target = _unique(_where(folder, IMG_DIR) / _safe_name(title or prompt[:50], "png"))
    try:
        from PIL import Image
        Image.open(io.BytesIO(data)).convert("RGBA").save(str(target))
    except Exception:
        target.write_bytes(data)
    push_undo(f"created {target.name}", _undo_delete(target))
    if open_after:
        _open(target)
    return f"Made {target.name} — saved at {_pretty(target)}" + (" and opened it." if open_after else ".")


def edit_document(path: str = "", name: str = "", find: str = "", replace: str = "",
                  append: str = "", instruction: str = "") -> str:
    """Change an existing text/markdown/docx file: replace a phrase, add to
    the end, or apply a written instruction (drafted by the model against
    the current text)."""
    from actions.file_controller import _find_target, _is_safe_path, _read_text_any
    target = _find_target(path, name, want="file")
    if target is None:
        return f"I couldn't find '{name or path}' to edit."
    if not _is_safe_path(target):
        return f"Access denied: {target}"
    suffix = target.suffix.lower()
    if suffix not in (".txt", ".md", ".docx", ".csv", ".json", ".py", ".html"):
        return f"I can edit text, markdown and Word files, not {suffix}."

    current = _read_text_any(target)
    if instruction and not (find or append):
        prompt = (f"Apply this instruction to the document and reply with the whole "
                  f"revised document only, same format, no commentary.\n"
                  f"Instruction: {instruction}\n\n---\n{current}")
        try:
            r = models.call("text", prompt)
            new = (getattr(r, "text", "") or "").strip()
            new = re.sub(r"^```[a-z]*\n|\n```$", "", new).strip()
        except Exception as exc:
            return f"I couldn't revise it: {exc}"
        if not new:
            return "The revision came back empty; nothing changed."
    elif find:
        if find not in current:
            return f"'{find}' isn't in {target.name}; nothing changed."
        new = current.replace(find, replace)
    elif append:
        new = current.rstrip("\n") + "\n\n" + append.strip() + "\n"
    else:
        return "Tell me what to change: a phrase to replace, text to add, or an instruction."

    try:
        if suffix == ".docx":
            _write_docx(target, "", new)
        else:
            target.write_text(new, encoding="utf-8")
    except Exception as exc:
        return f"I couldn't save the edit: {exc}"
    push_undo(f"edited {target.name}", _undo_restore(target, current, suffix))
    what = ("replaced " + repr(find[:40])) if find else ("appended" if append else "revised")
    return f"Edited {target.name} ({what}) — {_pretty(target)}"


def _undo_delete(target: Path):
    def _fn():
        try:
            target.unlink()
            return f"Removed {target.name}."
        except Exception as exc:
            return f"Could not remove {target.name}: {exc}"
    return _fn


def _undo_restore(target: Path, previous: str, suffix: str):
    def _fn():
        try:
            if suffix == ".docx":
                _write_docx(target, "", previous)
            else:
                target.write_text(previous, encoding="utf-8")
            return f"Restored {target.name}."
        except Exception as exc:
            return f"Could not restore {target.name}: {exc}"
    return _fn


def creator(parameters: dict | None = None, player=None, **_) -> str:
    p = parameters or {}
    action = (p.get("action") or "document").strip().lower()
    if player:
        try:
            player.write_log(f"[create] {action} {p.get('title') or p.get('prompt') or p.get('name') or ''}")
        except Exception:
            pass
    open_after = p.get("open", True)
    if isinstance(open_after, str):
        open_after = open_after.strip().lower() not in ("false", "no", "0")
    if action in ("image", "picture", "draw", "render", "poster", "logo"):
        return create_image(p.get("prompt") or p.get("brief") or p.get("content") or "",
                            title=p.get("title", ""), folder=p.get("folder", ""),
                            open_after=open_after)
    if action in ("edit", "revise", "change", "append", "replace"):
        return edit_document(path=p.get("path", ""), name=p.get("name", "") or p.get("title", ""),
                             find=p.get("find", ""), replace=p.get("replace", ""),
                             append=p.get("append", "") or (p.get("content", "") if action == "append" else ""),
                             instruction=p.get("instruction", "") or p.get("brief", ""))
    kind = p.get("kind") or p.get("format") or ("docx" if action == "document" else action)
    return create_document(kind=kind, title=p.get("title", ""), content=p.get("content", ""),
                           brief=p.get("brief", "") or p.get("prompt", ""),
                           folder=p.get("folder", ""), open_after=open_after)
