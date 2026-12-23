"""PDF text and pictures of pages: PDFKit on a Mac, pdfium everywhere else."""
from __future__ import annotations

import sys


def text(path, limit: int = 30_000) -> str:
    if sys.platform == "darwin":
        import Quartz
        from Foundation import NSURL
        doc = Quartz.PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
        return (doc.string() or "")[:limit] if doc else ""
    import pypdfium2
    doc = pypdfium2.PdfDocument(str(path))
    try:
        out, size = [], 0
        for page in doc:
            out.append(page.get_textpage().get_text_bounded())
            size += len(out[-1])
            if size >= limit:
                break
        return "\n".join(out)[:limit]
    finally:
        doc.close()


def page_png(pdf, png, width: float, height: float) -> None:
    """The first page as a picture of about width x height pixels."""
    import pypdfium2
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        page = doc[0]
        page.render(scale=width / page.get_width()).to_pil().resize((round(width), round(height))).save(str(png))
    finally:
        doc.close()
