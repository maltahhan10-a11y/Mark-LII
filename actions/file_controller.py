import os
import subprocess
import re
import shutil
import platform
from pathlib import Path
from datetime import datetime

# send2trash pulls in Foundation (~250 ms of objc start-up); it is only
# needed to delete something, so it is found here and imported on first use.
import importlib.util as _ilu
_SEND2TRASH = _ilu.find_spec("send2trash") is not None

from core.undo import push_undo

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

# Undo keeps a file's previous contents in memory so `write` can be reversed.
# Above this size it does not — a 200 MB log would sit in RAM for the rest of
# the session to protect an edit nobody is going to take back.
_UNDO_CONTENT_LIMIT = 1_000_000


def _undo_move(src: Path, dst: Path):
    """Reverse of a move: put it back where it came from."""
    def _fn():
        if not dst.exists():
            return f"'{dst.name}' is no longer there — nothing moved back."
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        return f"'{src.name}' is back in {src.parent.name}/."
    return _fn


def _undo_create(target: Path):
    """Reverse of a create: remove what we made — and only if we still made it.

    Deliberately refuses to touch a directory that has since been filled: the
    undo for 'create a folder' is not 'delete whatever ended up in it'."""
    def _fn():
        if not target.exists():
            return f"'{target.name}' is already gone."
        if target.is_dir():
            if any(target.iterdir()):
                return (f"'{target.name}' is not empty any more — "
                        f"leaving it alone rather than deleting your files.")
            target.rmdir()
        else:
            target.unlink()
        return f"Removed '{target.name}'."
    return _fn


def _undo_write(target: Path, previous: str | None):
    """Reverse of a write: restore the old contents, or remove a file that did
    not exist before the write created it."""
    def _fn():
        if previous is None:
            if target.exists():
                target.unlink()
                return f"Removed '{target.name}' — it did not exist before."
            return f"'{target.name}' is already gone."
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(previous, encoding="utf-8")
        return f"Restored the previous contents of '{target.name}'."
    return _fn


def _restore_from_trash(original: Path) -> str:
    """Best-effort undelete.

    delete_file uses send2trash, which is the right call: the file lands in the
    Recycle Bin / Trash where the person can also find it themselves. Getting it
    back out again is shell work and only reliable on Windows, where pywin32 is
    already a dependency. Everywhere else this says where the file is instead of
    pretending it failed — the file is not lost either way."""
    if _OS == "Windows":
        try:
            import win32com.client
            shell = win32com.client.Dispatch("Shell.Application")
            bin_folder = shell.NameSpace(10)      # ssfBITBUCKET
            for item in bin_folder.Items():
                if str(bin_folder.GetDetailsOf(item, 1)).strip().lower() == \
                        str(original.parent).strip().lower():
                    if str(item.Name).strip().lower() == original.name.strip().lower():
                        item.InvokeVerb("UNDELETE")
                        return f"'{original.name}' restored from the Recycle Bin."
        except Exception as e:
            print(f"[file] Recycle Bin restore failed: {e}")
    return (f"'{original.name}' is in the Recycle Bin — I could not pull it back "
            f"automatically, but it is there and can be restored by hand.")


_SAFE_ROOTS: list[Path] = [
    Path.home(),
]

def _is_safe_path(target: Path) -> bool:
    """Verilen path _SAFE_ROOTS içinde mi? Değilse işlemi reddet."""
    try:
        resolved = target.resolve()
        return any(
            resolved == root.resolve() or resolved.is_relative_to(root.resolve())
            for root in _SAFE_ROOTS
        )
    except Exception:
        return False

def _get_desktop() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_DESKTOP_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Desktop"

def _get_downloads() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_DOWNLOAD_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Downloads"

def _get_documents() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_DOCUMENTS_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Documents"

def _get_pictures() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_PICTURES_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Pictures"

def _get_music() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_MUSIC_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Music"

def _get_videos() -> Path:
    if _OS == "Linux":
        xdg = os.environ.get("XDG_VIDEOS_DIR", "")
        if xdg and Path(xdg).exists():
            return Path(xdg)
    return Path.home() / "Videos"


def _shortcuts() -> dict[str, Path]:
    return {
        "desktop":   _get_desktop(),
        "downloads": _get_downloads(),
        "download":  _get_downloads(),
        "documents": _get_documents(),
        "document":  _get_documents(),
        "docs":      _get_documents(),
        "pictures":  _get_pictures(),
        "photos":    _get_pictures(),
        "images":    _get_pictures(),
        "music":     _get_music(),
        "videos":    _get_videos(),
        "movies":    _get_videos(),
        "home":      Path.home(),
        "~":         Path.home(),
    }


# What people say around a folder name that is not part of it. "my downloads
# folder", "the Documents directory", "downloads/" all mean one thing, and
# the model repeats the user's words back, so the resolver has to hear them.
_FILLER = re.compile(r"^(?:my|the|in|into|inside|on|at|from|to)\s+|\s+(?:folder|directory|dir)$", re.I)


def _clean(raw: str) -> str:
    raw = (raw or "").strip().strip('"').strip("'").rstrip("/\\").strip()
    for _ in range(3):
        raw = _FILLER.sub("", raw).strip()
    return raw


def _resolve_path(raw: str) -> Path:
    shortcuts = _shortcuts()
    raw   = _clean(raw)
    lower = raw.lower()
    if not raw:
        return _get_desktop()
    if lower in shortcuts:
        return shortcuts[lower]
    # "~/Downloads/x" and "/Users/me/x" are already paths.
    if raw.startswith(("~", "/")):
        return Path(raw).expanduser()
    # A real folder directly under home, in any case: "projects", "Mark-LII".
    for child in _home_children():
        if child.name.lower() == lower:
            return child

    # "desktop/notes/a.md" and "desktop\notes\a.md" — a shortcut followed by a
    # sub-path.  Without this branch the whole string falls through to the
    # relative-path return below and is resolved against the process CWD instead
    # of the real Desktop: an "Access denied" when the project lives outside the
    # home directory, or — worse — a silent write into a stray "desktop" folder
    # inside the project when it lives inside it.
    head, sep, rest = raw.replace("\\", "/").partition("/")
    if sep and head.lower() in shortcuts:
        rest = rest.strip("/")
        return shortcuts[head.lower()] / rest if rest else shortcuts[head.lower()]

    return Path(raw).expanduser()


def _home_children() -> list[Path]:
    try:
        return [c for c in Path.home().iterdir() if c.is_dir() and not c.name.startswith(".")]
    except Exception:
        return []


# ── finding things by the name a person uses ───────────────────────────────
# The model gets "the physics report" or "that screenshot from earlier", not
# a path. So when an exact path does not exist, look for it the way the
# user would: by name, ignoring case and extension, in the places files
# actually live, newest first.

_SEARCH_ROOTS = ("desktop", "downloads", "documents", "pictures", "home")
_LOCATE_DEPTH = 3
_LOCATE_LIMIT = 4000        # entries scanned before giving up; keeps it under ~100 ms


def _walk(root: Path, depth: int):
    """Directories first at each level, bounded depth, skipping hidden things."""
    budget = _LOCATE_LIMIT
    stack = [(root, 0)]
    while stack and budget > 0:
        folder, d = stack.pop()
        try:
            entries = list(folder.iterdir())
        except Exception:
            continue
        for e in entries:
            budget -= 1
            if e.name.startswith(".") or e.name in ("node_modules", "venv", "Library"):
                continue
            yield e
            if e.is_dir() and d + 1 < depth:
                stack.append((e, d + 1))


def _score(query: str, candidate: Path) -> int:
    """Higher is better; 0 means no match."""
    q = query.lower().strip()
    name = candidate.name.lower()
    stem = candidate.stem.lower()
    if name == q or stem == q:
        return 100
    if stem.startswith(q) or name.startswith(q):
        return 70
    # every word of the query present, in any order: "physics report" ->
    # "IB_Physics_Report_final.docx"
    words = [w for w in re.split(r"[\s_\-.]+", q) if w]
    if words and all(w in name for w in words):
        return 55
    if q in name:
        return 40
    return 0


def _locate(query: str, want: str = "any", root: str = "") -> Path | None:
    """The best match for `query` -- a file, a folder, or either.

    Search the user's folders (or `root` when given); rank exact > prefix >
    all-words > substring, and break ties on modification time so "the
    report" is the one they were just working on.
    """
    query = _clean(query)
    if not query:
        return None
    # The query itself may already be a real path.
    direct = _resolve_path(query)
    if direct.exists() and (want == "any" or (want == "dir") == direct.is_dir()):
        return direct
    roots = [_resolve_path(root)] if root else [_shortcuts()[r] for r in _SEARCH_ROOTS]
    best: tuple[int, float, Path] | None = None
    seen: set[Path] = set()
    for r in roots:
        if not r.exists():
            continue
        depth = 1 if r == Path.home() else _LOCATE_DEPTH
        for e in _walk(r, depth):
            if e in seen:
                continue
            seen.add(e)
            if want == "dir" and not e.is_dir():
                continue
            if want == "file" and not e.is_file():
                continue
            sc = _score(query, e)
            if not sc:
                continue
            try:
                mt = e.stat().st_mtime
            except Exception:
                mt = 0.0
            key = (sc, mt, e)
            if best is None or key[:2] > best[:2]:
                best = key
    return best[2] if best else None


def _find_target(path: str, name: str = "", want: str = "any") -> Path | None:
    """`path` (+ optional `name` inside it) as a real location, or a best
    guess by name. This is what every action uses, so "open the physics
    report" and "read Downloads/report.pdf" both land."""
    base = _resolve_path(path) if path else _get_desktop()
    candidate = base / name if name else base
    if candidate.exists():
        return candidate
    if name:
        hit = _locate(name, want, root=path if base.exists() and base.is_dir() else "")
        if hit:
            return hit
    return _locate(path, want) if path else None


def _open_with_system(target: Path, reveal: bool = False) -> bool:
    try:
        if _OS == "Darwin":
            args = ["open", "-R", str(target)] if reveal else ["open", str(target)]
            subprocess.run(args, check=True, capture_output=True, timeout=10)
        elif _OS == "Windows":
            if reveal:
                from core.opener import reveal as show
                return show(target)
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.run(["xdg-open", str(target.parent if reveal else target)], timeout=10)
        return True
    except Exception:
        return False


def open_item(path: str, name: str = "", reveal: bool = False) -> str:
    """Open a file in its app, or a folder in the file manager. With
    `reveal`, show the item selected in its folder instead."""
    target = _find_target(path, name)
    if target is None:
        what = name or path or "that"
        return (f"I couldn't find anything called '{what}' on the Desktop, in "
                "Downloads, Documents or Pictures. Give me the folder or the exact name.")
    if not _is_safe_path(target):
        return f"Access denied: {target}"
    if not _open_with_system(target, reveal=reveal):
        return f"I found it at {target} but couldn't open it."
    kind = "folder" if target.is_dir() else "file"
    verb = "Showing" if reveal else "Opened"
    return f"{verb} the {kind} {target.name} — {target}"

def _pretty(target: Path) -> str:
    """~/Documents/x rather than /Users/name/Documents/x -- easier to say
    back, and the model reads these to the user."""
    try:
        return "~/" + str(target.resolve().relative_to(Path.home()))
    except Exception:
        return str(target)


def _format_size(b: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if b < 1024:
            return f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} TB"

def _safe_trash(target: Path) -> str:

    if not _SEND2TRASH:
        return (
            "send2trash is not installed. "
            "Run: pip install send2trash — "
            "Permanent deletion is disabled for safety."
        )
    import send2trash
    send2trash.send2trash(str(target))
    return f"Moved to Trash: {target.name}"


def list_files(path: str = "desktop", show_hidden: bool = False) -> str:
    try:
        target = _resolve_path(path)
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Path not found: {target}"
        if not target.is_dir():
            return f"Not a directory: {target}"

        items = []
        for item in sorted(target.iterdir()):
            if not show_hidden and item.name.startswith("."):
                continue
            if item.is_dir():
                items.append(f"📁 {item.name}/")
            else:
                size = _format_size(item.stat().st_size)
                items.append(f"📄 {item.name} ({size})")

        if not items:
            return f"Directory is empty: {target.name}/"

        return f"Contents of {target.name}/ ({len(items)} items):\n" + "\n".join(items)

    except PermissionError:
        return f"Permission denied: {path}"
    except Exception as e:
        return f"Error listing files: {e}"


def create_file(path: str, name: str = "", content: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        target.parent.mkdir(parents=True, exist_ok=True)
        existed = target.exists()
        previous = None
        if existed:
            try:
                previous = target.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                previous = None
        target.write_text(content, encoding="utf-8")
        push_undo(f"created {target.name}",
                  _undo_write(target, previous) if existed else _undo_create(target))
        return f"Created {target.name} — saved at {_pretty(target)}"
    except Exception as e:
        return f"Could not create file: {e}"


def create_folder(path: str, name: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        already = target.exists()
        target.mkdir(parents=True, exist_ok=True)
        # Only offer to undo a folder we actually made. "mkdir -p" on something
        # that was already there is not a change, and undoing it would delete a
        # directory the user has had for years.
        if not already:
            push_undo(f"created folder {target.name}", _undo_create(target))
        return f"Folder {'already existed' if already else 'created'}: {_pretty(target)}"
    except Exception as e:
        return f"Could not create folder: {e}"


def delete_file(path: str, name: str = "") -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Not found: {target.name}"

        # Güvenli dizin kontrolü — kritik kullanıcı klasörlerini koru
        protected = {
            _get_desktop(), _get_downloads(), _get_documents(),
            _get_pictures(), _get_music(), _get_videos(), Path.home()
        }
        if target.resolve() in {p.resolve() for p in protected}:
            return f"Protected directory, cannot delete: {target.name}"

        original = target.resolve()
        result   = _safe_trash(target)
        if result.startswith("Moved to Trash"):
            push_undo(f"deleted {original.name}",
                      lambda p=original: _restore_from_trash(p))
        return result

    except PermissionError:
        return f"Permission denied: {path}"
    except Exception as e:
        return f"Could not delete: {e}"


def move_file(path: str, name: str = "", destination: str = "") -> str:
    try:
        base   = _resolve_path(path)
        src    = (base / name) if name else base
        dst    = _resolve_path(destination) if destination else None

        if not src.exists():
            return f"Source not found: {src.name}"
        if dst is None:
            return "No destination specified."
        if not _is_safe_path(src):
            return f"Access denied (source): {src}"
        if not _is_safe_path(dst):
            return f"Access denied (destination): {dst}"

        if dst.is_dir():
            dst = dst / src.name

        dst.parent.mkdir(parents=True, exist_ok=True)
        origin = src.resolve()
        shutil.move(str(src), str(dst))
        push_undo(f"moved {origin.name} to {dst.parent.name}/",
                  _undo_move(origin, dst.resolve()))
        return f"Moved: {src.name} → {dst.parent.name}/"

    except Exception as e:
        return f"Could not move: {e}"


def copy_file(path: str, name: str = "", destination: str = "") -> str:
    try:
        base = _resolve_path(path)
        src  = (base / name) if name else base
        dst  = _resolve_path(destination) if destination else None

        if not src.exists():
            return f"Source not found: {src.name}"
        if dst is None:
            return "No destination specified."
        if not _is_safe_path(src):
            return f"Access denied (source): {src}"
        if not _is_safe_path(dst):
            return f"Access denied (destination): {dst}"

        if dst.is_dir():
            dst = dst / src.name

        dst.parent.mkdir(parents=True, exist_ok=True)

        if src.is_dir():
            shutil.copytree(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))

        # The undo for a copy is deleting the copy — never the original.
        _copy = dst.resolve()
        def _undo_copy():
            if not _copy.exists():
                return f"The copy '{_copy.name}' is already gone."
            if _copy.is_dir():
                shutil.rmtree(_copy)
            else:
                _copy.unlink()
            return f"Removed the copy in {_copy.parent.name}/."
        push_undo(f"copied {src.name} to {dst.parent.name}/", _undo_copy)

        return f"Copied: {src.name} → {dst.parent.name}/"

    except Exception as e:
        return f"Could not copy: {e}"


def rename_file(path: str, name: str = "", new_name: str = "") -> str:
    try:
        base     = _resolve_path(path)
        target   = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.exists():
            return f"Not found: {target.name}"
        if not new_name:
            return "No new name provided."

        new_path = target.parent / new_name
        if new_path.exists():
            return f"A file named '{new_name}' already exists here."

        old_path = target.resolve()
        target.rename(new_path)
        push_undo(f"renamed {old_path.name} to {new_name}",
                  _undo_move(old_path, new_path.resolve()))
        return f"Renamed: {target.name} → {new_name}"

    except Exception as e:
        return f"Could not rename: {e}"


def read_file(path: str, name: str = "", max_chars: int = 4000) -> str:
    try:
        target = _find_target(path, name, want="file")
        if target is None:
            return f"I couldn't find a file called '{name or path}'."
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        if not target.is_file():
            return f"Not a file: {target.name}"

        content = _read_text_any(target)
        if len(content) > max_chars:
            content = content[:max_chars] + f"\n\n[Truncated — {len(content)} total chars]"
        return content

    except Exception as e:
        return f"Could not read file: {e}"


def _read_text_any(target: Path) -> str:
    """Plain text from the formats people actually keep: text, Word, Excel."""
    suffix = target.suffix.lower()
    if suffix == ".docx":
        import docx
        d = docx.Document(str(target))
        # Headings come back as Markdown '#' lines, so an edit that rewrites
        # the file keeps its structure instead of flattening it to prose.
        parts = []
        for para in d.paragraphs:
            style = (para.style.name if para.style is not None else "") or ""
            m = re.match(r"(?:Heading|Title)\s*(\d)?", style)
            if m and para.text.strip():
                level = 1 if style == "Title" else min(int(m.group(1) or 1), 6)
                parts.append("#" * level + " " + para.text)
            elif "List" in style and para.text.strip():
                parts.append("- " + para.text)
            else:
                parts.append(para.text)
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(parts)
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(str(target), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            out.append(f"## {ws.title}")
            for row in ws.iter_rows(values_only=True):
                if any(v is not None for v in row):
                    out.append(", ".join("" if v is None else str(v) for v in row))
        return "\n".join(out)
    if suffix == ".pptx":
        from pptx import Presentation
        prs = Presentation(str(target))
        out = []
        for i, slide in enumerate(prs.slides, 1):
            out.append(f"## Slide {i}")
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    out.append(shape.text_frame.text)
        return "\n".join(out)
    return target.read_text(encoding="utf-8", errors="ignore")


def write_file(path: str, name: str = "", content: str = "",
               append: bool = False) -> str:
    try:
        base   = _resolve_path(path)
        target = (base / name) if name else base
        if not _is_safe_path(target):
            return f"Access denied: {target}"
        target.parent.mkdir(parents=True, exist_ok=True)

        # Snapshot before writing. None means "did not exist", which is a
        # different undo (delete it) from "existed and had this in it".
        previous: str | None = None
        undoable = True
        if target.exists():
            try:
                if target.stat().st_size > _UNDO_CONTENT_LIMIT:
                    undoable = False       # too large to hold in memory
                else:
                    previous = target.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                undoable = False           # binary, locked, unreadable

        mode = "a" if append else "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(content)

        action = "Appended to" if append else "Written to"
        if undoable:
            push_undo(f"wrote to {target.name}", _undo_write(target, previous))
            return f"{action}: {target.name}"
        return (f"{action}: {target.name}. "
                f"(Too large to keep a copy of the old contents, so this one "
                f"cannot be undone.)")
    except Exception as e:
        return f"Could not write file: {e}"


def find_files(name: str = "", extension: str = "",
               path: str = "home", max_results: int = 20) -> str:
    try:
        search_path = _resolve_path(path)
        if not _is_safe_path(search_path):
            return f"Access denied: {search_path}"
        if not search_path.exists():
            return f"Search path not found: {path}"

        results    = []
        dir_count  = 0
        max_dirs   = 500  # performans + güvenlik limiti

        for item in search_path.rglob("*"):
            if item.is_dir():
                dir_count += 1
                if dir_count > max_dirs:
                    break
                continue
            if not item.is_file():
                continue
            if extension and item.suffix.lower() != extension.lower():
                continue
            if name and name.lower() not in item.name.lower():
                continue
            size = _format_size(item.stat().st_size)
            results.append(f"📄 {item.name} ({size}) — {item.parent}")
            if len(results) >= max_results:
                break

        if not results:
            query = name or extension or "files"
            return f"No {query} found in {search_path.name}/"

        return f"Found {len(results)} file(s):\n" + "\n".join(results)

    except Exception as e:
        return f"Search error: {e}"


def get_largest_files(path: str = "downloads", count: int = 10) -> str:
    count = min(count, 50)  # maksimum 50
    try:
        search_path = _resolve_path(path)
        if not _is_safe_path(search_path):
            return f"Access denied: {search_path}"
        if not search_path.exists():
            return f"Path not found: {path}"

        files = []
        for item in search_path.rglob("*"):
            if item.is_file():
                try:
                    files.append((item.stat().st_size, item))
                except Exception:
                    continue

        files.sort(reverse=True)
        top = files[:count]

        if not top:
            return "No files found."

        lines = [f"Top {len(top)} largest files in {search_path.name}/:"]
        for size, f in top:
            lines.append(f"  {_format_size(size):>10}  {f.name}  ({f.parent})")

        return "\n".join(lines)

    except Exception as e:
        return f"Error: {e}"


def get_disk_usage(path: str = "home") -> str:
    try:
        target = _resolve_path(path)
        usage  = shutil.disk_usage(target)
        pct    = usage.used / usage.total * 100
        return (
            f"Disk usage ({target}):\n"
            f"  Total : {_format_size(usage.total)}\n"
            f"  Used  : {_format_size(usage.used)} ({pct:.1f}%)\n"
            f"  Free  : {_format_size(usage.free)}"
        )
    except Exception as e:
        return f"Could not get disk usage: {e}"


def organize(folder: str = "desktop", by: str = "type") -> str:
    """Sort loose files in a folder into subfolders. Undoable in one step.

    `by="type"` groups by what the file is; `by="date"` groups by the month it
    was last modified, which is what a Downloads folder usually wants -- there
    the useful question is "what did I get last week", not "which of these 400
    files are PDFs".
    """
    type_map = {
        "Images":    {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".heic"},
        "Documents": {".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx",
                      ".ppt", ".pptx", ".csv", ".odt", ".ods", ".odp"},
        "Videos":    {".mp4", ".avi", ".mkv", ".mov", ".wmv", ".flv", ".webm", ".m4v"},
        "Music":     {".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a"},
        "Archives":  {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
        "Code":      {".py", ".js", ".ts", ".html", ".css", ".json", ".xml",
                      ".cpp", ".java", ".cs", ".go", ".rs", ".sh"},
    }

    target_root = _resolve_path(folder)
    if not target_root.exists() or not target_root.is_dir():
        return f"There is no folder at {target_root}."
    if not _is_safe_path(target_root):
        return f"I will not reorganise {target_root} — it is outside your home folder."
    by = (by or "type").strip().lower()

    label = target_root.name or str(target_root)
    moved, skipped = [], []
    journal: list[tuple[Path, Path]] = []   # (where it was, where it went)

    try:
        for item in target_root.iterdir():
            # Klasörlere, gizli dosyalara ve organize klasörlerine dokunma
            if item.is_dir() or item.name.startswith("."):
                continue
            if item.name in {k for k in type_map}:
                continue

            if by == "date":
                # Group by the month the file arrived. Anything undated falls
                # back to type grouping rather than a folder called "Unknown".
                try:
                    stamp = datetime.fromtimestamp(item.stat().st_mtime)
                    target_dir = target_root / stamp.strftime("%Y-%m %B")
                except Exception:
                    target_dir = target_root / "Others"
            else:
                ext        = item.suffix.lower()
                target_dir = target_root / "Others"
                for group, exts in type_map.items():
                    if ext in exts:
                        target_dir = target_root / group
                        break

            target_dir.mkdir(exist_ok=True)
            new_path = target_dir / item.name

            if new_path.exists():
                skipped.append(item.name)
                continue

            origin = item.resolve()
            shutil.move(str(item), str(new_path))
            journal.append((origin, new_path.resolve()))
            moved.append(f"{item.name} → {target_dir.name}/")

        # One command, dozens of moves — so one undo that reverses all of them.
        # Without this, "organize my desktop" is the single least reversible
        # thing the assistant can do to a person's files, and it was completely
        # ungated.
        if journal:
            def _undo_organize(entries=tuple(journal)):
                restored = 0
                for origin, moved_to in entries:
                    try:
                        if moved_to.exists():
                            origin.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(moved_to), str(origin))
                            restored += 1
                    except Exception as e:
                        print(f"[file] undo organize: {moved_to.name}: {e}")
                # Clear away the folders we created, but only while they are
                # empty — anything the user put in since stays.
                for folder in {m.parent for _o, m in entries}:
                    try:
                        if folder.exists() and folder.is_dir() and not any(folder.iterdir()):
                            folder.rmdir()
                    except Exception:
                        pass
                return f"{restored} file(s) put back."
            push_undo(f"organised {label} ({len(journal)} files)", _undo_organize)

        made = sorted({m.split(" → ")[1].rstrip("/") for m in moved})
        result = f"{label} organised: {len(moved)} files moved"
        result += f" into {', '.join(made)}." if made else "."
        if not moved and not skipped:
            result = f"{label} is already tidy — nothing loose to move."
        if moved:
            preview = moved[:8]
            result += "\n" + "\n".join(preview)
            if len(moved) > 8:
                result += f"\n... and {len(moved) - 8} more."
        if skipped:
            result += f"\n{len(skipped)} file(s) skipped (name conflict)."
        return result

    except Exception as e:
        return f"Could not organise {label}: {e}"


def organize_desktop() -> str:
    """Kept so existing callers and saved phrasings keep working."""
    return organize("desktop", "type")


def get_file_info(path: str, name: str = "") -> str:
    try:
        target = _find_target(path, name)
        if target is None:
            return f"I couldn't find '{name or path}'."
        if not _is_safe_path(target):
            return f"Access denied: {target}"

        stat = target.stat()
        info = {
            "Name":      target.name,
            "Type":      "Folder" if target.is_dir() else "File",
            "Size":      _format_size(stat.st_size),
            "Location":  str(target.parent),
            "Created":   datetime.fromtimestamp(stat.st_ctime).strftime("%Y-%m-%d %H:%M"),
            "Modified":  datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
            "Extension": target.suffix or "—",
        }
        return "\n".join(f"  {k}: {v}" for k, v in info.items())

    except Exception as e:
        return f"Could not get file info: {e}"

def file_controller(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = params.get("action", "").lower().strip()
    path   = params.get("path", "desktop")
    name   = params.get("name", "")

    if player:
        player.write_log(f"[file] {action} {name or path}")

    try:
        if action == "list":
            return list_files(path)

        elif action == "create_file":
            return create_file(path, name=name, content=params.get("content", ""))

        elif action == "create_folder":
            return create_folder(path, name=name)

        elif action == "delete":
            return delete_file(path, name=name)

        elif action == "move":
            return move_file(path, name=name, destination=params.get("destination", ""))

        elif action == "copy":
            return copy_file(path, name=name, destination=params.get("destination", ""))

        elif action == "rename":
            return rename_file(path, name=name, new_name=params.get("new_name", ""))

        elif action == "read":
            return read_file(path, name=name)

        elif action == "write":
            return write_file(
                path, name=name,
                content=params.get("content", ""),
                append=params.get("append", False)
            )

        elif action == "find":
            return find_files(
                name=name or params.get("name", ""),
                extension=params.get("extension", ""),
                path=path,
                max_results=min(int(params.get("max_results", 20)), 50),
            )

        elif action == "largest":
            return get_largest_files(
                path=path,
                count=int(params.get("count", 10)),
            )

        elif action == "disk_usage":
            return get_disk_usage(path)

        elif action in ("organize", "organize_desktop", "organise", "tidy", "sort"):
            # "organize_desktop" stays valid; the folder now comes from the
            # same 'path' argument every other action already uses.
            # `path` defaults to "desktop" for every other action; for a
            # tidy-up with no folder named, Downloads is what people mean.
            raw = (params.get("path") or params.get("folder") or "").strip()
            where = raw or ("desktop" if action == "organize_desktop" else "downloads")
            return organize(where, params.get("by", "type"))

        elif action == "info":
            return get_file_info(path, name=name)

        elif action in ("open", "launch", "show"):
            return open_item(path, name=name)

        elif action in ("reveal", "show_in_finder", "locate", "where"):
            return open_item(path, name=name, reveal=True)

        else:
            return f"Unknown action: '{action}'"

    except Exception as e:
        return f"File controller error ({action}): {e}"