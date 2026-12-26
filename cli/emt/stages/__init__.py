"""Stage registry. A stage's commands are exactly what its module declares; nothing else is reachable.

Each stage module defines ``STAGE = Stage(...)``. ``folder`` (``stage-<number>-<name>``) names both its
harness directories ``harnesses/<project>/<folder>/harness-<id>/`` and its prompts ``prompts/<folder>/``;
``command`` is the launcher written into each harness directory (``./<command>.py``).

A stage with several roles (rewriter and normalizer, the auditors …) declares ``roles``; each role has
its own launcher, commands and prompts (``prompts/<folder>/<role>/``), and a harness is created for one
role (``harness create --role``).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from emt.errors import ToolError


@dataclass
class Command:
    help: str
    run: Callable  # run(ctx, args) -> dict | list | str
    args: Callable = lambda parser: None
    text: Callable | None = None  # optional plain-text renderer for non --json output


@dataclass
class Role:
    command: str
    title: str
    commands: dict[str, Command]
    kinds: dict[str, Callable] = field(default_factory=dict)


@dataclass
class Stage:
    number: int
    name: str
    command: str
    title: str
    commands: dict[str, Command]
    kinds: dict[str, Callable] = field(default_factory=dict)  # submit kind -> validator(ctx, content) -> problems
    settings: dict = field(default_factory=dict)  # stage parameters rendered into prompts
    # A harness of this stage continues the work of one harness of that earlier stage (``harness create --from``).
    continues: str | None = None
    roles: dict[str, Role] = field(default_factory=dict)
    role: str | None = None  # set on the per-role view returned by ``as_role``
    # The stage looks only at the original work, not at adapted edition blocks (stage 8), which are derived from it.
    originals_only: bool = False

    @property
    def folder(self):
        return f"stage-{self.number}-{self.name}"

    @property
    def skill_name(self):
        return f"emt-{self.name}" + (f"-{self.role}" if self.role else "")

    @property
    def prompt_dir(self):
        return f"{self.folder}/{self.role}" if self.role else self.folder

    def as_role(self, role):
        """This stage as seen by a harness of one role: that role's launcher, commands and kinds."""
        if not self.roles:
            if role:
                raise ToolError(f"阶段 {self.name} 没有角色之分")
            return self
        if role not in self.roles:
            raise ToolError(f"阶段 {self.name} 须指定角色：{', '.join(self.roles)}")
        r = self.roles[role]
        return replace(self, command=r.command, title=f"{self.title}（{r.title}）", commands=r.commands,
                       kinds=r.kinds, role=role)


def for_harness(reg):
    return get(reg["stage"]).as_role(reg.get("data", {}).get("role"))


class Context:
    """What a stage command may use: the store, its own registration and directory."""

    def __init__(self, layout, project, store, harness, stage):
        self.layout = layout
        self.project = project
        self.store = store
        self.harness = harness
        self.stage = stage
        self.dir = Path(harness["path"])

    @property
    def origin(self):
        """The earlier-stage harness this one continues (``harness create --from``), or None."""
        return self.harness.get("data", {}).get("from")

    @property
    def actor(self):
        return f"harness:{self.harness['id']}"


_REGISTRY = None


def registry():
    global _REGISTRY
    if _REGISTRY is not None:
        return _REGISTRY
    from emt.stages import adapt, channel, final, inspection, reading, rewrite, rules, unification
    stages = [inspection.STAGE, reading.STAGE, rules.STAGE, unification.STAGE, adapt.STAGE, channel.STAGE, rewrite.STAGE,
              final.STAGE]
    found, commands = {}, set()
    for stage in stages:
        names = [r.command for r in stage.roles.values()] if stage.roles else [stage.command]
        if stage.name in found or any(s.number == stage.number for s in found.values()) or commands & set(names) \
                or len(set(names)) != len(names):
            raise ToolError(f"阶段编号、名称或命令名重复: {stage.folder}/{'、'.join(names)}")
        commands |= set(names)
        found[stage.name] = stage
    _REGISTRY = found
    return found


def get(name):
    stages = registry()
    if name not in stages:
        raise ToolError(f"未知阶段 {name}；已注册：{', '.join(stages)}")
    return stages[name]
