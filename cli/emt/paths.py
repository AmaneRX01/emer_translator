"""Fixed layout of one installation; EMT_ROOT relocates it (tests, second checkouts)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from emt.errors import ToolError

INSTALL = Path(__file__).resolve().parents[2]
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# Keys that never become file names (topics, evidence, shared documents): any text without
# whitespace or the separators used in source keys (<harness>:<topic>#<n>) and paths.
KEY = re.compile(r"[^\s/\\:#]{1,120}")


def check_name(value, what="名称"):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ToolError(f"{what} 只能包含字母、数字、点、横线和下划线，且以字母或数字开头: {value!r}")
    return value


class Layout:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("EMT_ROOT") or INSTALL).resolve()
        self.cli = INSTALL / "cli"
        self.harness_gen = INSTALL / "harness_gen"
        self.prompts = Path(os.environ.get("EMT_PROMPTS") or INSTALL / "prompts").resolve()
        self.ui = INSTALL / "ui"
        self.projects = self.root / "projects"
        self.harnesses = self.root / "harnesses"

    def project(self, name):
        return self.projects / check_name(name, "项目名")

    def data(self, name):
        """The project's databases; the only folder harness sandboxes may write (see harness_gen)."""
        return self.project(name) / "data"

    def db(self, name):
        return self.data(name) / "project.db"

    def project_names(self):
        """Projects with a database, sorted."""
        return sorted(p.parent.parent.name for p in self.projects.glob("*/data/project.db"))

    def harness(self, project, stage_folder, hid):
        """harnesses/<project>/stage-<n>-<name>/harness-<id>/"""
        return (self.harnesses / check_name(project, "项目名") / check_name(stage_folder, "阶段目录")
                / f"harness-{check_name(hid, 'harness id')}")
