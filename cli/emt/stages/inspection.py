"""Stage 1: inspect the imported source before translating. Read-only; the harness writes report.md itself."""
from __future__ import annotations

from emt.stages import Stage, common

STAGE = Stage(
    number=1,
    name="inspection",
    command="inspect",
    title="原文核对",
    commands=common.pick("brief", "stats", "blocks", "block", "speakers", "chapters", "choices", "graph",
                         "search"),
    originals_only=True,
)
