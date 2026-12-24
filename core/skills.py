"""
Agent Skills: reusable instructions, loaded progressively.

A skill is a directory containing SKILL.md -- YAML frontmatter plus a Markdown
instruction body. Only name + description belong in the index (cheap enough to
keep in context all the time); the body is read only when a capability is
actually needed. Skills are INSTRUCTIONS: tool access is MCP, executable code
is plugins/, scheduling is automations. Standard: SKILL.md + frontmatter, in
the spirit of github.com/anthropics/skills.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
SKILLS_DIR = BASE_DIR / "skills"
SKILL_FILE = "SKILL.md"

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_WORD_RE = re.compile(r"[a-z0-9]+")
_META_KEYS = ("name", "description", "version", "license", "allowed_tools", "path")
_STOPWORDS = frozenset(("a an and are as at be can could do does for from how i in is it me my of on or "
                       "please should that the this to was what when where which who why will with you your").split())


class SkillError(Exception):
    """A skill is malformed, unsafe, or cannot be loaded."""


# --------------------------------------------------------------------------- YAML
def _parse_yaml(text: str) -> dict[str, Any]:
    """Parse flat frontmatter. PyYAML is used when installed; the stdlib subset
    parser is always the fallback, so PyYAML is never a dependency."""
    try:
        import yaml  # type: ignore
    except ImportError:
        return _parse_yaml_min(text)
    try:
        data = yaml.safe_load(text)
    except Exception as exc:                      # yaml.YAMLError, tabs, anything odd
        raise SkillError(f"invalid YAML frontmatter: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise SkillError("frontmatter must be a mapping of key: value")
    return data


def _parse_yaml_min(text: str) -> dict[str, Any]:
    """Flat YAML subset: `key: value`, quoted or bare scalars, `[inline, list]` and `- item` lists."""
    out: dict[str, Any] = {}
    key: Optional[str] = None
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and key is not None:
            items = out.get(key)
            if items in ("", None):
                items = out[key] = []
            if not isinstance(items, list):
                raise SkillError(f"mixed scalar and list for '{key}'")
            items.append(_scalar(stripped[2:]))
            continue
        if ":" not in raw or raw[:1].isspace():
            raise SkillError(f"unsupported frontmatter line: {raw!r}")
        k, _, v = raw.partition(":")
        key = k.strip()
        if not key:
            raise SkillError(f"empty frontmatter key: {raw!r}")
        v = v.strip()
        if not v:
            out[key] = ""
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            out[key] = [_scalar(x) for x in inner.split(",")] if inner else []
        else:
            out[key] = _scalar(v)
    return out


def _scalar(value: str) -> str:
    value = value.strip()
    if value[:1] in "\"'":
        end = value.rfind(value[0])
        quote, inner = value[0], value[1:end] if end > 0 else value[1:]
        if quote == '"':
            return inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner.replace("''", "'")
    return re.split(r"\s+#", value, maxsplit=1)[0].rstrip()   # bare scalar: strip comment


def _normalize(raw: dict[Any, Any]) -> dict[str, Any]:
    """Frontmatter -> flat metadata with canonical keys (allowed_tools is a list)."""
    meta: dict[str, Any] = {}
    for k, v in raw.items():
        key = str(k).strip().replace("_", "-")
        if key == "allowed-tools":
            if isinstance(v, str):
                items = v.split(",")
            elif isinstance(v, (list, tuple)):
                items = [str(x) for x in v]
            elif v is None:
                items = []
            else:
                items = [str(v)]
            meta["allowed_tools"] = [x.strip() for x in items if x.strip()]
        elif isinstance(v, dict):
            continue                              # nested maps are not part of the flat subset
        elif isinstance(v, list):
            meta[key] = ", ".join(str(x) for x in v)
        elif v is None:
            meta[key] = ""
        else:
            meta[key] = str(v).strip()
    for k in ("name", "description", "version", "license"):
        meta.setdefault(k, "")
    meta.setdefault("allowed_tools", [])
    return meta


# --------------------------------------------------------------------------- parsing
def _split_frontmatter(text: str) -> tuple[str, str]:
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("missing YAML frontmatter (the file must start with ---)")
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1:]).strip("\n")
    raise SkillError("unterminated frontmatter (no closing ---)")


def _check_name(name: Any) -> Optional[str]:
    """A skill name is an id, never a path. Returns a problem string or None."""
    if not isinstance(name, str) or not name:
        return "missing required 'name'"
    if (name in (".", "..") or "/" in name or "\\" in name
            or Path(name).is_absolute() or (len(name) > 1 and name[1] == ":")):
        return f"'{name}' is not a plain skill id (path separators, '..' and absolute paths are rejected)"
    if not _NAME_RE.match(name):
        return f"'{name}' must match {_NAME_RE.pattern} (lowercase letters, digits, dashes)"
    return None


def _read_skill(skill_dir: Path) -> dict[str, Any]:
    md = skill_dir / SKILL_FILE
    try:
        text = md.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillError(f"{md}: cannot read: {exc}") from exc
    front, body = _split_frontmatter(text)
    meta = _normalize(_parse_yaml(front))
    problem = _check_name(meta.get("name"))
    if problem:
        raise SkillError(f"{md}: {problem}")
    if meta["name"] != skill_dir.name:
        raise SkillError(f"{md}: name '{meta['name']}' does not match directory '{skill_dir.name}'")
    if not meta["description"]:
        raise SkillError(f"{md}: missing required 'description'")
    meta["path"] = str(skill_dir)
    return {"meta": meta, "body": body.strip()}


def _resources(skill_dir: Path) -> list[str]:
    """Relative files under the skill dir (SKILL.md excluded). Listed, never
    executed; symlinks resolving outside the skill dir are omitted."""
    root = skill_dir.resolve()
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(skill_dir, followlinks=False):
        dirnames.sort()
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if filename == SKILL_FILE or not path.is_file():
                continue
            try:
                if not path.resolve().is_relative_to(root):
                    continue
            except OSError:
                continue
            out.append(path.relative_to(skill_dir).as_posix())
    return out


# --------------------------------------------------------------------------- library
class SkillLibrary:
    """Progressive loader over one or more skills roots (default: repo skills/).
    The index is cached per root until a SKILL.md's mtime or size changes."""

    def __init__(self, roots: Iterable[str | Path] | None = None):
        self.roots = [Path(r).expanduser() for r in ([SKILLS_DIR] if roots is None else roots)]
        self._cache: dict[Path, tuple[tuple, list[dict[str, Any]]]] = {}

    def _roots(self, root: str | Path | None) -> list[Path]:
        return list(self.roots) if root is None else [Path(root).expanduser()]

    @staticmethod
    def _signature(root: Path) -> tuple:
        if not root.is_dir():
            return ()
        sig = []
        for md in sorted(root.glob("*/SKILL.md")):
            try:
                st = md.stat()
            except OSError:
                continue
            sig.append((str(md), st.st_mtime_ns, st.st_size))
        return tuple(sig)

    def _scan(self, root: Path) -> list[dict[str, Any]]:
        """Parsed entries (or {'error', 'path'}) for one root, cached by mtime."""
        sig = self._signature(root)
        cached = self._cache.get(root)
        if cached is not None and cached[0] == sig:
            return cached[1]
        entries: list[dict[str, Any]] = []
        resolved_root = root.resolve() if root.is_dir() else root
        for md in sorted(root.glob("*/SKILL.md")):
            skill_dir = md.parent
            if skill_dir.name.startswith(("_", ".")):     # _template, .drafts: not skills
                continue
            try:
                if (not skill_dir.resolve().is_relative_to(resolved_root)
                        or not md.resolve().is_relative_to(resolved_root)):
                    raise SkillError(f"{skill_dir}: resolves outside the skills root")
                entries.append(_read_skill(skill_dir))
            except (SkillError, OSError) as exc:
                entries.append({"error": str(exc), "path": str(skill_dir)})
        self._cache[root] = (sig, entries)
        return entries

    def index(self, root: str | Path | None = None) -> list[dict]:
        """Metadata for every valid skill, sorted by name. The body is never included."""
        rows: list[dict] = []
        seen: set[str] = set()
        for r in self._roots(root):
            for entry in self._scan(r):
                meta = entry.get("meta")
                if not meta or meta["name"] in seen:
                    continue                              # first root wins on duplicates
                seen.add(meta["name"])
                rows.append({k: meta.get(k, [] if k == "allowed_tools" else "") for k in _META_KEYS})
        rows.sort(key=lambda row: row["name"])
        return rows

    def _find(self, name: str, root: str | Path | None) -> Path:
        problem = _check_name(name)
        if problem:
            raise SkillError(problem)
        for r in self._roots(root):
            skill_dir = r / name
            md = skill_dir / SKILL_FILE
            if not md.is_file():
                continue
            try:
                resolved = r.resolve()
                if (not skill_dir.resolve().is_relative_to(resolved)
                        or not md.resolve().is_relative_to(resolved)):
                    raise SkillError(f"skill '{name}' resolves outside the skills root")
            except OSError as exc:
                raise SkillError(f"skill '{name}': {exc}") from exc
            return skill_dir
        raise KeyError(f"skill not found: {name}")

    def load(self, name: str, root: str | Path | None = None) -> dict:
        """Full skill: metadata, instruction body and resource listing."""
        entry = _read_skill(self._find(name, root))
        out = dict(entry["meta"])
        out["instructions"] = entry["body"]
        out["resources"] = _resources(Path(out["path"]))
        out["meta"] = dict(entry["meta"])
        return out

    def format_for_prompt(self, name: str, max_chars: int = 6000,
                          root: str | Path | None = None) -> str:
        """The skill as a prompt fragment, truncated to max_chars -- the closing
        tag is always kept so the injected block stays well formed."""
        skill = self.load(name, root)
        open_tag, close_tag = f'<skill name="{skill["name"]}">', "</skill>"
        content = f'{skill["description"]}\n\n{skill["instructions"]}'.strip()
        if len(open_tag) + len(content) + len(close_tag) + 2 <= max_chars:
            return f"{open_tag}\n{content}\n{close_tag}"
        budget = max_chars - len(open_tag) - len(close_tag) - 3   # 2 newlines + ellipsis
        if budget < 20:
            return (open_tag[: max(0, max_chars - len(close_tag))] + close_tag)[:max_chars]
        cut = content[:budget]
        for sep in ("\n", " "):
            pos = cut.rfind(sep)
            if pos > budget // 2:
                cut = cut[:pos]
                break
        return f"{open_tag}\n{cut.rstrip()}…\n{close_tag}"

    def discover_and_match(self, query: str, limit: int = 5,
                           root: str | Path | None = None) -> list[dict]:
        """Cheap keyword score over name + description (no model call), so an
        assistant can pick which skill to load from a user request."""
        terms = [w for w in _WORD_RE.findall(str(query).lower())
                 if len(w) > 1 and w not in _STOPWORDS]
        if not terms:
            return []
        phrase = " ".join(terms)
        scored = []
        for row in self.index(root):
            name, desc = row["name"].lower(), row["description"].lower()
            score = 0
            for term in set(terms):
                if term in name:
                    score += 3
                if term in desc:
                    score += 1
            if phrase in f"{name} {desc}":
                score += 4
            if score:
                scored.append({**row, "score": score})
        scored.sort(key=lambda r: (-r["score"], r["name"]))
        return scored[: max(0, int(limit))]

    def validate(self, root: str | Path | None = None) -> list[str]:
        """Every problem found: bad frontmatter, missing fields, bad names,
        duplicates across roots, path escapes, missing roots."""
        problems: list[str] = []
        names: dict[str, list[str]] = {}
        for r in self._roots(root):
            if not r.is_dir():
                problems.append(f"skills root does not exist: {r}")
                continue
            for entry in self._scan(r):
                if "error" in entry:
                    problems.append(entry["error"])
                else:
                    names.setdefault(entry["meta"]["name"], []).append(entry["meta"]["path"])
        for name, paths in sorted(names.items()):
            if len(paths) > 1:
                problems.append(f"duplicate skill name '{name}': {', '.join(sorted(paths))}")
        return problems


# Convenience API over the repo's default skills root.
_default = SkillLibrary()
def index(root=None): return _default.index(root)
def load(name, root=None): return _default.load(name, root)
def format_for_prompt(name, max_chars=6000, root=None): return _default.format_for_prompt(name, max_chars, root)
def discover_and_match(query, limit=5, root=None): return _default.discover_and_match(query, limit, root)
def validate(root=None): return _default.validate(root)
