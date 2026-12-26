"""Prompts live in prompts/ for humans to edit; this renders them.

Layout: ``prompts/stage-<n>-<name>/[<role>/]{task,skill}.md`` per stage (and role), ``prompts/shared/`` for common parts.
Syntax: ``{{name}}`` substitutes a value, ``{{> shared/file}}`` includes ``prompts/shared/file.md``.
Unknown placeholders are an error, so a typo never reaches a harness silently.
"""
from __future__ import annotations

import re

from emt.errors import ToolError

TOKEN = re.compile(r"\{\{\s*(>\s*)?([A-Za-z0-9_./-]+)\s*\}\}")
_TEXTS = {}  # (path, mtime, size) -> text: prompt files are read once per version


class Prompts:
    def __init__(self, layout):
        self.root = layout.prompts

    def _read(self, relative):
        path = (self.root / relative).with_suffix(".md")
        try:
            stat = path.stat()
        except OSError:
            raise ToolError(f"找不到 prompt: {path}") from None
        key = (path, stat.st_mtime_ns, stat.st_size)
        if key not in _TEXTS:
            _TEXTS[key] = path.read_text(encoding="utf-8")
        return path, _TEXTS[key]

    def render(self, relative, values, _seen=()):
        """(text, {relative paths}) of one prompt and everything it includes."""
        path, text = self._read(relative)
        if relative in _seen:
            raise ToolError(f"prompt 循环包含: {' -> '.join((*_seen, relative))}")
        used = {path.relative_to(self.root).as_posix()}

        def substitute(match):
            include, name = match.group(1), match.group(2)
            if include:
                body, files = self.render(name, values, (*_seen, relative))
                used.update(files)
                return body
            if name not in values:
                raise ToolError(f"{path}: 未定义的占位符 {{{{{name}}}}}")
            return str(values[name])

        return TOKEN.sub(substitute, text), used

    def stage(self, stage, name, values):
        return self.render(f"{stage.prompt_dir}/{name}", values)
