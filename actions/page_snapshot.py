"""Structured page understanding for the browser agent.

Screenshots are the last resort. Before anything is clicked, the page is read
the way a screen reader reads it: the interactive elements in document order,
each with a stable ref, an accessibility-ish role and name, and the state that
matters (value, placeholder, href, disabled, checked, bounding box when one
exists). This module turns a live page into that structure and formats it for
the model. No Playwright import is needed -- any object with an async
``evaluate`` works -- so it stays testable without a browser.

The loop callers should follow::

    snap = await capture(page)
    print(to_text(snap))              # model sees [e12] button 'Continue'
    el = ref_for(snap, "e12")         # resolve a ref to role/name/state
    await page.get_by_role(el["role"], name=el["name"]).click()
    snap = await capture(page)       # re-capture to verify it landed

Never guess coordinates: act by selector or role/name derived from this data,
then capture again and check the page actually changed.
"""
from __future__ import annotations

INTERACTIVE_SELECTOR = (
    "a,button,input,select,textarea,summary,[role],[contenteditable],"
    "[onclick],[tabindex]"
)

# One JS function: walk the DOM, drop hidden nodes, name and describe what is
# left, cap the result, and hand back title/url/text with the elements.
_SNAPSHOT_JS = r"""
(opts) => {
  const maxElements = (opts && opts.maxElements) || 200;
  const maxTextChars = (opts && opts.maxTextChars) || 8000;
  const SELECTOR = "a,button,input,select,textarea,summary,[role],[contenteditable],[onclick],[tabindex]";
  const ROLE_BY_TAG = {a: "link", button: "button", select: "combobox",
                       textarea: "textbox", summary: "button"};
  const INPUT_ROLES = {checkbox: "checkbox", radio: "radio", search: "searchbox",
                       range: "slider", submit: "button", button: "button",
                       reset: "button", file: "button"};

  const isVisible = (el) => {
    if (el.closest && el.closest('[aria-hidden="true"]')) return false;
    if (el.offsetParent === null) return false;
    const style = window.getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none";
  };

  const textOf = (node) =>
    ((node && (node.innerText || node.textContent)) || "").replace(/\s+/g, " ").trim();

  const nameOf = (el) => {
    const aria = (el.getAttribute("aria-label") || "").trim();
    if (aria) return aria;
    const ids = el.getAttribute("aria-labelledby");
    if (ids) {
      const labelled = ids.split(/\s+/)
        .map((id) => textOf(document.getElementById(id))).join(" ").trim();
      if (labelled) return labelled;
    }
    const alt = (el.getAttribute("alt") || "").trim();
    if (alt) return alt;
    const placeholder = (el.getAttribute("placeholder") || "").trim();
    if (placeholder) return placeholder;
    const text = textOf(el);
    if (text) return text;
    return el.value != null ? String(el.value).trim() : "";
  };

  const roleOf = (el) => {
    const explicit = (el.getAttribute("role") || "").trim().split(/\s+/)[0];
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === "input") {
      const type = (el.type || "text").toLowerCase();
      return INPUT_ROLES[type] || "textbox";
    }
    if (tag === "a") return el.hasAttribute("href") ? "link" : "generic";
    if (el.isContentEditable) return "textbox";
    return ROLE_BY_TAG[tag] || "";
  };

  const nodes = Array.from(document.querySelectorAll(SELECTOR)).filter(isVisible);
  const elements = nodes.slice(0, maxElements).map((el, index) => {
    const tag = el.tagName.toLowerCase();
    const rect = el.getBoundingClientRect();
    const bbox = (rect.width || rect.height)
      ? [Math.round(rect.x), Math.round(rect.y),
         Math.round(rect.width), Math.round(rect.height)]
      : null;
    return {
      ref: "e" + (index + 1),
      role: roleOf(el),
      name: nameOf(el).slice(0, 200),
      tag: tag,
      type: tag === "input"
        ? String(el.type || "text").toLowerCase()
        : (el.getAttribute("type") || "").toLowerCase(),
      value: el.value != null ? String(el.value).slice(0, 200) : "",
      placeholder: el.getAttribute("placeholder") || "",
      href: String(el.href || el.getAttribute("href") || ""),
      disabled: Boolean(el.disabled) || el.getAttribute("aria-disabled") === "true",
      checked: Boolean(el.checked),
      bbox: bbox,
    };
  });

  const text = (document.body ? (document.body.innerText || "") : "").trim();
  return {
    url: location.href,
    title: document.title || "",
    elements: elements,
    text: text.slice(0, maxTextChars),
    truncated: nodes.length > maxElements || text.length > maxTextChars,
  };
}
"""

_TRUNCATED = "\n… truncated"


def _clean(value, limit: int = 300) -> str:
    """Collapse whitespace and cap a string field."""
    return " ".join(str(value or "").split())[:limit]


def _bbox(value):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        return [int(round(float(v))) for v in value]
    except (TypeError, ValueError):
        return None


def _normalise(payload: dict, max_elements: int, max_text_chars: int) -> dict:
    elements = []
    for raw in (payload.get("elements") or [])[:max_elements]:
        if not isinstance(raw, dict):
            continue
        elements.append({
            "ref": f"e{len(elements) + 1}",
            "role": _clean(raw.get("role"), 40).lower(),
            "name": _clean(raw.get("name"), 200),
            "tag": _clean(raw.get("tag"), 20).lower(),
            "type": _clean(raw.get("type"), 30).lower(),
            "value": _clean(raw.get("value"), 200),
            "placeholder": _clean(raw.get("placeholder"), 100),
            "href": _clean(raw.get("href"), 500),
            "disabled": bool(raw.get("disabled")),
            "checked": bool(raw.get("checked")),
            "bbox": _bbox(raw.get("bbox")),
        })
    text = str(payload.get("text") or "")
    return {
        "url": _clean(payload.get("url"), 1000) or "about:blank",
        "title": _clean(payload.get("title"), 300),
        "elements": elements,
        "text": text[:max_text_chars].strip(),
        "truncated": bool(payload.get("truncated")) or len(text) > max_text_chars,
    }


async def capture(page, max_elements: int = 200, max_text_chars: int = 8000) -> dict:
    """Read the page into ``{url, title, elements, text, truncated}``.

    ``page`` only needs an async ``evaluate(script, arg)``. If evaluation
    fails the page is not readable and ``{'ok': False, 'error': ...}`` is
    returned instead of raising.
    """
    try:
        payload = await page.evaluate(
            _SNAPSHOT_JS,
            {"maxElements": int(max_elements), "maxTextChars": int(max_text_chars)},
        )
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(payload, dict):
        return {"ok": False, "error": "page.evaluate returned no snapshot payload"}
    return _normalise(payload, max_elements, max_text_chars)


def ref_for(snapshot: dict, ref: str):
    """The element carrying ``ref`` (``'e12'``), or None."""
    wanted = str(ref or "").strip().lower()
    for element in (snapshot or {}).get("elements") or []:
        if str(element.get("ref") or "").lower() == wanted:
            return element
    return None


def find(snapshot: dict, text: str, role: str = None) -> list:
    """Elements whose name contains ``text`` (case-insensitive), by role too."""
    needle = str(text or "").lower()
    wanted_role = str(role or "").strip().lower()
    found = []
    for element in (snapshot or {}).get("elements") or []:
        if needle not in str(element.get("name") or "").lower():
            continue
        if wanted_role and str(element.get("role") or "").lower() != wanted_role:
            continue
        found.append(element)
    return found


def _element_line(element: dict) -> str:
    ref = element.get("ref") or "?"
    tag = str(element.get("tag") or "").lower()
    role = element.get("role") or tag or "element"
    label = f"input {element.get('type') or 'text'}" if tag == "input" else role
    parts = [f"[{ref}] {label}"]
    name = element.get("name") or ""
    placeholder = element.get("placeholder") or ""
    if name and not (tag == "input" and name == placeholder):
        parts.append(f"'{name}'")
    if tag in ("input", "textarea", "select") or role in (
        "textbox", "searchbox", "combobox",
    ):
        if placeholder:
            parts.append(f"placeholder='{placeholder}'")
        parts.append(f"value='{element.get('value') or ''}'")
    elif element.get("href") and not name:
        parts.append(element["href"])
    if element.get("disabled"):
        parts.append("(disabled)")
    if element.get("checked"):
        parts.append("(checked)")
    return " ".join(parts)


def _clip(text: str, max_chars: int) -> str:
    limit = max(0, int(max_chars))
    if len(text) <= limit:
        return text
    marker = _TRUNCATED if limit > len(_TRUNCATED) else ""
    return text[: limit - len(marker)] + marker


def to_text(snapshot: dict, max_chars: int = 4000) -> str:
    """Compact model-friendly rendering: header plus one line per element."""
    if not snapshot:
        return "No page snapshot."
    if snapshot.get("ok") is False:
        return _clip(f"Page snapshot failed: {snapshot.get('error') or 'unknown error'}",
                     max_chars)
    lines = [
        f"URL: {snapshot.get('url') or 'about:blank'}",
        f"TITLE: {snapshot.get('title') or '(untitled)'}",
    ]
    lines.extend(_element_line(el) for el in snapshot.get("elements") or [])
    return _clip("\n".join(lines), max_chars)


def describe(snapshot: dict) -> str:
    """One line: interactive element / link / input counts, truncation flag."""
    if not snapshot:
        return "no page snapshot"
    if snapshot.get("ok") is False:
        return f"page snapshot failed: {snapshot.get('error') or 'unknown error'}"
    elements = snapshot.get("elements") or []
    links = sum(1 for el in elements
                if el.get("tag") == "a" or el.get("role") == "link")
    inputs = sum(1 for el in elements
                 if el.get("tag") in ("input", "textarea", "select")
                 or el.get("role") in ("textbox", "searchbox", "combobox",
                                       "checkbox", "radio", "slider"))
    suffix = " (truncated)" if snapshot.get("truncated") else ""
    title = snapshot.get("title") or "(untitled)"
    return (f"{title}: {len(elements)} interactive elements, "
            f"{links} links, {inputs} inputs{suffix}")
