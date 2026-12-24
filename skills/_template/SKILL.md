---
# Copy this folder to skills/<your-skill>/ and rename it to match `name`.
# Folders starting with "_" or "." are ignored by the loader, so this template
# never shows up as a real skill.
name: my-skill                  # required. 2-64 chars: lowercase letters, digits, dashes
description: One or two sentences on WHAT this skill does and WHEN to use it. The model only sees this line up front, so make it specific and trigger-rich.
version: 0.1.0                  # optional
license: MIT                    # optional
allowed-tools: [read_file, write_file]   # optional hints for tool access; never executed
---

# My Skill

Use this skill when the user asks for ... (one clear sentence expanding on the
description's "when").

## Instructions

1. State the goal in one line before doing anything.
2. Do the work step by step:
   - Prefer the simplest approach that satisfies the request.
   - If a detail is missing, make a reasonable assumption and say so.
3. Check the result against the original request.
4. Finish with a short summary of what changed and anything left undone.

## Examples

- "..." -> ...
- "..." -> ...

## Notes

- Keep this file focused; long reference material belongs in `references/`
  next to it (those files are listed as resources, not loaded automatically).
- Scripts under `scripts/` are resources only: this loader lists them and never
  executes them.
