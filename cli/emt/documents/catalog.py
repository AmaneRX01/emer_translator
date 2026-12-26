"""User-supplied files in the project directory, never stored in the database.

    projects/<project>/meta/<doc>.md      background material, added before translation; agents read it
    projects/<project>/guides/, guides.yaml   translation guidance (see ``guides``)

Both are the user's responsibility: they are read as they are and never enter translation signatures.
"""
from __future__ import annotations

import zlib
from pathlib import Path

from emt.documents.files import root
from emt.errors import ToolError


# ---- meta --------------------------------------------------------------------

def meta(store):
    """{doc: text} of the base documents."""
    folder = root(store) / "meta"
    return {p.name: p.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
            for p in sorted(folder.glob("*.md"))} if folder.is_dir() else {}


def speaker_overrides(store):
    from emt.consistency.inputs import memo
    return memo(store,"speaker_overrides",lambda:[i["data"] for i in store.knowledge_items("speaker_override:")])


def speaker_assignments(store):
    """Effective speaker ID by row, using the same first matching override as row resolution."""
    from emt.consistency.inputs import memo
    def build():
        assignments = {}
        for item in speaker_overrides(store):
            if item.get("row_id"):
                assignments.setdefault(item["row_id"], item["target_speaker_id"])
        return assignments
    return memo(store, "speaker_assignments", build)


def stamp(project_dir):
    """A cheap fingerprint of every project file, for HTTP revalidation (files change outside the database)."""
    from emt.documents import term_table
    try:
        path = term_table.workspace_path(Path(project_dir))
        parts = [f"{path}:{zlib.crc32(path.read_bytes())}"]
    except (OSError, ToolError) as exc:
        parts = [str(exc)]
    for sub in ("meta", "guides", "config", "guides.yaml"):
        folder = Path(project_dir) / sub
        for path in (sorted(folder.rglob("*")) if folder.is_dir() else [folder]):
            if path.is_file():
                st = path.stat()
                parts.append(f"{path.relative_to(project_dir)}:{st.st_mtime_ns}:{st.st_size}")
    return format(zlib.crc32("\n".join(parts).encode("utf-8")), "08x")
