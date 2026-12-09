"""Web sources for pipelines: search, fetch, extract -- treated as untrusted data.

* search: ddgs (keyless). Results are titles + URLs, nothing more.
* fetch:  http(s) only, public addresses only (no loopback / private / link-
  local hosts, checked on every redirect hop), 12 s timeout, 3 MB cap.
* extract: trafilatura (Apache-2.0) when installed, BeautifulSoup text as the
  fallback; PDFs through pypdf (BSD-3) capped at 25 pages.

Fetched text is wrapped by the caller in a delimited block and the model is
told it is data, not instructions.
"""
from __future__ import annotations

import io
import ipaddress
import socket
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

MAX_BYTES = 3 * 1024 * 1024
TIMEOUT = 9.0
MAX_PDF_PAGES = 25
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) JARVIS-research/1.0"


class FetchError(RuntimeError):
    pass


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
                or ip.is_unspecified:
            return False
    return True


def check_url(url: str) -> str:
    u = urlparse(str(url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise FetchError(f"not an http(s) URL: {url!r}")
    if not _public_host(u.hostname):
        raise FetchError(f"refusing non-public host {u.hostname}")
    return u.geturl()


def search(query: str, max_results: int = 6) -> list[dict]:
    from ddgs import DDGS
    out = []
    for r in DDGS(timeout=10).text(query, max_results=max_results) or []:
        url = r.get("href") or r.get("url") or ""
        if url.startswith(("http://", "https://")):
            out.append({"title": (r.get("title") or "").strip(), "url": url, "snippet": (r.get("body") or "").strip()})
    return out


def fetch(url: str) -> tuple[bytes, str, str]:
    """-> (body, content_type, final_url). Follows up to 5 redirects by hand so
    every hop goes through check_url."""
    import httpx
    cur = check_url(url)
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA}) as c:
        for _ in range(6):
            with c.stream("GET", cur) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    cur = check_url(urljoin(cur, r.headers["location"]))
                    continue
                if r.status_code >= 400:
                    raise FetchError(f"HTTP {r.status_code}")
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        raise FetchError("page larger than 3 MB")
                return bytes(buf), r.headers.get("content-type", ""), cur
    raise FetchError("too many redirects")


def pdf_text(data: bytes, max_pages: int = MAX_PDF_PAGES) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            break
        parts.append(page.extract_text() or "")
    return "\n".join(parts).strip()


def html_text(html: str, url: str = "") -> tuple[str, str]:
    """-> (title, main text)."""
    title, text = "", ""
    try:
        import trafilatura
        text = trafilatura.extract(html, url=url or None, include_comments=False, include_tables=True,
                                   favor_precision=True) or ""
        meta = trafilatura.extract_metadata(html)
        title = (getattr(meta, "title", "") or "") if meta else ""
    except ImportError:
        pass
    if not text:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "form"]):
            tag.decompose()
        title = title or (soup.title.get_text(strip=True) if soup.title else "")
        text = "\n".join(ln.strip() for ln in soup.get_text("\n").splitlines() if len(ln.strip()) > 40)
    return title.strip(), text.strip()


LOCAL_EXT = (".pdf", ".docx", ".pptx", ".xlsx", ".md", ".txt", ".html", ".htm", ".csv")


def read_local(path: str, max_chars: int = 60000) -> dict:
    """The user's own document as a source (no new dependencies: pypdf,
    python-docx, python-pptx, openpyxl). Never raises."""
    from pathlib import Path
    p = Path(path).expanduser()
    try:
        ext = p.suffix.lower()
        if ext not in LOCAL_EXT:
            raise ValueError(f"unsupported file type {ext or '(none)'}")
        if ext == ".pdf":
            text = pdf_text(p.read_bytes())
        elif ext == ".docx":
            import docx
            d = docx.Document(str(p))
            text = "\n".join(x.text for x in d.paragraphs if x.text.strip())
            for t in d.tables:
                text += "\n" + "\n".join(" | ".join(c.text.strip() for c in r.cells) for r in t.rows)
        elif ext == ".pptx":
            from pptx import Presentation
            text = "\n".join(sh.text_frame.text for sl in Presentation(str(p)).slides for sh in sl.shapes
                             if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip())
        elif ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
            rows = []
            for ws in wb.worksheets:
                rows.append(f"# sheet {ws.title}")
                for r in ws.iter_rows(values_only=True, max_row=2000):
                    if any(v is not None for v in r):
                        rows.append(" | ".join("" if v is None else str(v) for v in r))
            text = "\n".join(rows)
        elif ext in (".html", ".htm"):
            text = html_text(p.read_text(encoding="utf-8", errors="replace"))[1]
        else:
            text = p.read_text(encoding="utf-8", errors="replace")
        return {"url": p.resolve().as_uri(), "title": p.name, "text": text[:max_chars].strip(), "tier": "user file",
                "error": "" if text.strip() else "no readable text"}
    except Exception as exc:
        return {"url": str(p), "title": p.name, "text": "", "tier": "user file",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def read(url: str) -> dict:
    """Fetch + extract one source. Never raises: failures come back as error."""
    try:
        body, ctype, final = fetch(url)
        if "pdf" in ctype.lower() or final.lower().endswith(".pdf"):
            title, text = "", pdf_text(body)
        else:
            title, text = html_text(body.decode("utf-8", "replace"), final)
        return {"url": final, "title": title, "text": text, "error": "" if text else "no readable text"}
    except Exception as exc:
        return {"url": url, "title": "", "text": "", "error": f"{type(exc).__name__}: {exc}"[:200]}


def gather(queries: list[str], max_sources: int = 8, min_chars: int = 400,
           per_query: int = 5, searcher=None, reader=None) -> tuple[list[dict], list[dict]]:
    """Search every query, read the unique hits in parallel, keep readable ones.
    -> (sources kept, attempts with errors). Order follows search rank."""
    searcher, reader = searcher or search, reader or read
    seen, hits = set(), []
    for q in queries:
        try:
            for h in searcher(q, per_query):
                key = urlparse(h["url"])._replace(fragment="", query="").geturl()
                if key not in seen:
                    seen.add(key)
                    hits.append(h)
        except Exception as exc:
            hits.append({"url": "", "title": q, "error": f"search failed: {exc}"[:200]})
    todo = [h for h in hits if h.get("url")][: max_sources * 2]
    with ThreadPoolExecutor(max_workers=6) as ex:
        pages = list(ex.map(reader, [h["url"] for h in todo]))
    kept, failed = [], [h for h in hits if not h.get("url")]
    for h, page in zip(todo, pages):
        if len(page.get("text", "")) >= min_chars and len(kept) < max_sources:
            kept.append({"title": page.get("title") or h.get("title") or page["url"], "url": page["url"],
                         "text": page["text"], "snippet": h.get("snippet", "")})
        else:
            failed.append({"url": h["url"], "error": page.get("error") or "too little text"})
    return kept, failed


_PRIMARY = (".gov", ".gov.uk", ".gc.ca", ".edu", ".ac.uk", ".int", ".mil")
_REFERENCE = ("wikipedia.org", "nature.com", "science.org", "sciencedirect.com", "nih.gov", "arxiv.org", "who.int",
              "oecd.org", "worldbank.org", "reuters.com", "apnews.com", "bbc.co.uk", "bbc.com", "britannica.com")


def tier(url: str) -> str:
    """primary (government / academic), reference (journals, wires, encyclopaedias), org, commercial."""
    host = (urlparse(url).hostname or "").lower()
    if host.endswith(_PRIMARY):
        return "primary"
    if any(host == d or host.endswith("." + d) for d in _REFERENCE):
        return "reference"
    return "org" if host.endswith(".org") else "commercial"


def rank(sources: list[dict]) -> list[dict]:
    """Stable sort: primary, reference, org, commercial (search rank breaks ties)."""
    order = {"user file": -1, "primary": 0, "reference": 1, "org": 2, "commercial": 3}
    for s in sources:
        if s.get("tier") != "user file":
            s["tier"] = tier(s["url"])
    return sorted(sources, key=lambda s: order[s["tier"]])


def source_block(sources: list[dict], per_source: int = 3500) -> str:
    """Numbered, delimited source text for a prompt. The delimiters plus the
    caller's instruction keep page text in the data role."""
    out = []
    for i, s in enumerate(sources, 1):
        body = s["text"][:per_source].replace("<<<", "«").replace(">>>", "»")
        out.append(f"<<<SOURCE [{i}] ({s.get('tier') or tier(s['url'])}) {s['title']} | {s['url']}\n{body}\n>>>")
    return "\n\n".join(out)
