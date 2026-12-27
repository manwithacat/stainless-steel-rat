# Copyright 2026 James Barlow
# SPDX-License-Identifier: Apache-2.0
"""Source patches carried by genomes: structural validation and application of unified diffs.

A genome patch is ``{"format": "unified-diff", "text": "..."}``. Validation is
structural and never touches a file system: every file section has ``---`` and
``+++`` headers, paths are relative and stay inside the tree, and every hunk's
line counts match its header. Whether the patch applies to a particular source
tree, and whether that tree then builds, is a stage of the task's evaluator
ladder (see :func:`apply_text`), not part of admission to the population.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
import re

FORMAT = "unified-diff"
MAX_BYTES = 256 * 1024
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list = field(default_factory=list)


@dataclass
class FilePatch:
    old_path: str | None
    new_path: str | None
    hunks: list = field(default_factory=list)

    @property
    def path(self) -> str:
        return self.new_path or self.old_path


def _strip_prefix(raw: str) -> str | None:
    name = raw.split("\t", 1)[0].strip()
    if name == "/dev/null":
        return None
    if name.startswith(("a/", "b/")):
        name = name[2:]
    return name


def _check_path(name: str | None, errors: list) -> None:
    if name is None:
        return
    pure = PurePosixPath(name)
    if not name or "\x00" in name or "\\" in name:
        errors.append(f"invalid path {name!r}")
    elif pure.is_absolute() or ".." in pure.parts or name.startswith("~"):
        errors.append(f"path escapes the source tree: {name!r}")


def parse(text: str) -> tuple[list, list]:
    """Parse a unified diff. Returns ``(file_patches, errors)``."""
    errors: list = []
    files: list = []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    i = 0
    current = None
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- "):
            if i + 1 >= len(lines) or not lines[i + 1].startswith("+++ "):
                errors.append(f"line {i + 1}: '---' header without '+++'")
                break
            old, new = _strip_prefix(line[4:]), _strip_prefix(lines[i + 1][4:])
            if old is None and new is None:
                errors.append(f"line {i + 1}: both sides are /dev/null")
            _check_path(old, errors)
            _check_path(new, errors)
            current = FilePatch(old, new)
            files.append(current)
            i += 2
            continue
        match = _HUNK.match(line)
        if match:
            if current is None:
                errors.append(f"line {i + 1}: hunk before any file header")
                break
            a, b, c, d = match.groups()
            hunk = Hunk(int(a), int(b) if b is not None else 1, int(c), int(d) if d is not None else 1)
            i += 1
            old_seen = new_seen = 0
            while i < len(lines) and (old_seen < hunk.old_count or new_seen < hunk.new_count):
                body = lines[i]
                tag = body[:1]
                if tag == " " or body == "":
                    old_seen += 1
                    new_seen += 1
                    hunk.lines.append(" " + body[1:])
                elif tag == "-":
                    old_seen += 1
                    hunk.lines.append(body)
                elif tag == "+":
                    new_seen += 1
                    hunk.lines.append(body)
                elif tag == "\\":
                    pass
                else:
                    break
                i += 1
            while i < len(lines) and lines[i].startswith("\\"):
                i += 1
            if (old_seen, new_seen) != (hunk.old_count, hunk.new_count):
                errors.append(f"{current.path}: hunk @@ -{a} +{c} @@ line counts do not match its header")
            current.hunks.append(hunk)
            continue
        if line.startswith(("diff ", "index ", "new file mode", "deleted file mode", "similarity", "rename ")):
            i += 1
            continue
        if line.strip() == "" and current is None:
            i += 1
            continue
        errors.append(f"line {i + 1}: unexpected content outside a hunk")
        break
    if not files and not errors:
        errors.append("no file sections in patch")
    for patch in files:
        if not patch.hunks:
            errors.append(f"{patch.path}: file section has no hunks")
    return files, errors


def validate(patch, max_bytes: int = MAX_BYTES, allowed_prefixes=None) -> list[str]:
    """Every structural problem with a genome patch; ``None`` (no patch) is valid."""
    if patch is None:
        return []
    if not isinstance(patch, dict) or set(patch) - {"format", "text", "base"}:
        return ["patch must be an object with format, text and optional base"]
    if patch.get("format") != FORMAT:
        return [f"patch format must be {FORMAT!r}"]
    text = patch.get("text")
    if not isinstance(text, str) or not text.strip():
        return ["patch text must be a non-empty string"]
    if len(text.encode("utf-8")) > max_bytes:
        return [f"patch exceeds {max_bytes} bytes"]
    if "base" in patch and not isinstance(patch["base"], (str, type(None))):
        return ["patch base must be a string (for example a tree hash) or null"]
    files, errors = parse(text)
    if allowed_prefixes is not None:
        for f in files:
            for name in (f.old_path, f.new_path):
                if name is not None and not any(name == p or name.startswith(p.rstrip("/") + "/")
                                                for p in allowed_prefixes):
                    errors.append(f"path {name!r} is outside the plugin's patchable prefixes")
    return errors


def apply_text(file_patch: FilePatch, old_text: str | None) -> str | None:
    """Apply one file section to the old file text; returns the new text (``None`` for a deletion).

    Raises ``ValueError`` if a context or removed line does not match.
    """
    old_lines = [] if old_text is None else old_text.split("\n")
    trailing_newline = old_text is None or old_text.endswith("\n")
    if old_text is not None and trailing_newline:
        old_lines.pop()
    out, cursor = [], 0
    for hunk in file_patch.hunks:
        start = max(hunk.old_start - 1, 0) if hunk.old_count else hunk.old_start
        if start < cursor or start > len(old_lines):
            raise ValueError(f"{file_patch.path}: hunk at line {hunk.old_start} is out of order or out of range")
        out.extend(old_lines[cursor:start])
        cursor = start
        for line in hunk.lines:
            tag, body = line[:1], line[1:]
            if tag in (" ", "-"):
                if cursor >= len(old_lines) or old_lines[cursor] != body:
                    raise ValueError(f"{file_patch.path}: line {cursor + 1} does not match the patch context")
                cursor += 1
                if tag == " ":
                    out.append(body)
            else:
                out.append(body)
    out.extend(old_lines[cursor:])
    if file_patch.new_path is None:
        return None
    return "\n".join(out) + ("\n" if out and trailing_newline else "")
