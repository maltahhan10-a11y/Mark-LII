"""The Windows Search index: what Spotlight is on a Mac."""
from __future__ import annotations

from pathlib import Path

EXTENSIONS = {"pdf": (".pdf",), "word": (".docx", ".doc", ".rtf", ".odt"), "slides": (".pptx", ".ppt", ".odp"),
              "sheet": (".xlsx", ".xls", ".csv", ".ods"), "image": (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".bmp"),
              "text": (".txt", ".md"), "code": (".py", ".js", ".ts", ".c", ".cpp", ".cs", ".java", ".go", ".rs", ".html", ".css")}


def _safe(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum() or ch in " -_.").strip()


def statement(keyword: str, roots: list, kind: str = "any", since_days: int | None = None, limit: int = 120) -> str:
    """The query. Only letters, digits and a few marks of `keyword` get in."""
    word = _safe(keyword)
    where = [f"(CONTAINS(*, '\"{word}*\"') OR System.FileName LIKE '%{word}%')"]
    scopes = [f"SCOPE='file:{str(r).replace(chr(39), chr(39) * 2)}'" for r in roots]
    if scopes:
        where.append("(" + " OR ".join(scopes) + ")")
    if kind in EXTENSIONS:
        where.append("(" + " OR ".join(f"System.FileExtension='{e}'" for e in EXTENSIONS[kind]) + ")")
    if since_days:
        from datetime import datetime, timedelta, timezone
        since = datetime.now(timezone.utc) - timedelta(days=int(since_days))
        where.append(f"System.DateModified >= '{since:%Y-%m-%d %H:%M:%S}'")
    return f"SELECT TOP {int(limit)} System.ItemPathDisplay FROM SYSTEMINDEX WHERE " + " AND ".join(where)


def _rows(sql: str) -> list[str]:
    from core.win import com
    link = com.create("ADODB.Connection")
    link.CommandTimeout = 10
    link.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
    try:
        found, _count = link.Execute(sql)[:2]
        out = []
        while not found.EOF:
            out.append(str(found.Fields.Item(0).Value))
            found.MoveNext()
        return out
    finally:
        link.Close()


def find(keyword: str, roots: list, kind: str = "any", since_days: int | None = None, limit: int = 120) -> list[str]:
    if not _safe(keyword):
        return []
    try:
        return _rows(statement(keyword, roots, kind, since_days, limit))
    except Exception as exc:
        print(f"[Search] the Windows index did not answer: {exc}")
        return by_name(keyword, roots, kind, limit)


def by_name(keyword: str, roots: list, kind: str = "any", limit: int = 120) -> list[str]:
    """Without the index (it can be switched off): file names only."""
    import os
    word, ends, out = keyword.lower(), EXTENSIONS.get(kind), []
    for root in roots:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith((".", "node_modules"))]
            out += [str(Path(folder) / f) for f in files
                    if word in f.lower() and (not ends or f.lower().endswith(ends))]
            if len(out) >= limit:
                return out[:limit]
    return out


def larger_than(size: int, root, limit: int = 400) -> list[str]:
    folder = str(root).replace("'", "''")
    return _rows(f"SELECT TOP {int(limit)} System.ItemPathDisplay FROM SYSTEMINDEX WHERE SCOPE='file:{folder}' "
                 f"AND System.Size > {int(size)} ORDER BY System.Size DESC")
