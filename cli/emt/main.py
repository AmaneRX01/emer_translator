"""Two entries into one core.

* ``run_stage``: called by a generated stage launcher (``harnesses/<project>/stage-<n>-<name>/harness-<id>/<command>.py``).
  Identity comes from the launcher's own directory and the project's harness registry, never
  from arguments: the registry decides the stage, and only that stage's commands exist.
* ``main``: the administrator CLI (``python cli/emt.py ...``); refused inside harness directories.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from emt.errors import ToolError
from emt.paths import Layout
from emt.database import Store
from emt import stages


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ToolError(message)


def emit(result, as_json=False):
    """Print one command's result: JSON for the administrator CLI, text for a harness."""
    payload, code = result if isinstance(result, tuple) else (result, 0)
    print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json and not isinstance(payload, str) else payload)
    return code


def render(result, command):
    """(text, exit code) of a stage command. A harness never receives JSON; only its submissions are JSON."""
    from emt.stages.common import plain
    payload, code = result if isinstance(result, tuple) else (result, 0)
    if isinstance(payload, str):
        return payload, code
    return (command.text(payload) if command.text is not None else plain(payload)), code


def _utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def resolve_harness(layout, harness_dir, via, command=None):
    """(project, store, registration, stage) for a launcher directory, or ToolError."""
    directory = Path(harness_dir).resolve()
    if not directory.is_relative_to(layout.harnesses):
        raise ToolError(f"启动器不在 harness 目录 {layout.harnesses} 之下")
    parts = directory.relative_to(layout.harnesses).parts
    if len(parts) != 3:
        raise ToolError("启动器目录必须是 harnesses/<项目>/stage-<编号>-<阶段>/harness-<id>")
    project, stage_folder, harness_folder = parts
    db = layout.db(project)
    if not db.is_file():
        raise ToolError(f"项目 {project} 不存在")
    read_snapshot = stage_folder == stages.get("translate").folder and command not in ("packet", "submit", "ask", "reply", "ack")
    store = Store(db, read_snapshot=read_snapshot)
    try:
        reg = store.harness_at(directory)
        if reg is None:
            raise ToolError("本目录没有在项目中登记为 harness")
        stage = stages.for_harness(reg)
        if harness_folder != f"harness-{reg['id']}" or stage_folder != stage.folder:
            raise ToolError("目录位置与登记不符，请由管理员重新生成")
        if reg["status"] != "active":
            raise ToolError(f"harness {reg['id']} 已停用")
        if via != stage.command:
            raise ToolError(f"本目录属于阶段 {stage.name}，只能使用 python ./{stage.command}.py")
    except BaseException:
        store.close()
        raise
    return project, store, reg, stage


def stage_parser(stage):
    p = Parser(prog=f"python ./{stage.command}.py", description=f"阶段 {stage.name}：{stage.title}")
    sub = p.add_subparsers(dest="command", required=True, metavar="命令")
    for name, command in stage.commands.items():
        command.args(sub.add_parser(name, help=command.help, description=command.help))
    return p


def execute_stage(harness_dir, via, argv, root=None):
    """(result, command, args) of one launcher call before it is printed; ToolError propagates."""
    layout = Layout(root)
    project, store, reg, stage = resolve_harness(layout, harness_dir, via, argv[0] if argv else None)
    with store:
        args = stage_parser(stage).parse_args(argv)
        command = stage.commands[args.command]
        ctx = stages.Context(layout, project, store, reg, stage)
        from emt.consistency.inputs import operation
        return operation(store, command.run, ctx, args), command, args


def run_stage(harness_dir, via, argv=None, root=None):
    _utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        result, command, _ = execute_stage(harness_dir, via, argv, root)
        return emit(render(result, command))
    except ToolError as exc:
        print(f"{via}: {exc}", file=sys.stderr)
        return 2


def main(argv=None):
    _utf8()
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        layout = Layout()
        here = Path.cwd().resolve()
        if here.is_relative_to(layout.harnesses) and here != layout.harnesses:
            raise ToolError("harness 目录内不能使用管理入口，请使用本目录的阶段命令")
        from emt import commands
        args = commands.parser(argv).parse_args(argv)
        return emit(commands.run(layout, args), as_json=True)
    except ToolError as exc:
        print(f"emt: {exc}", file=sys.stderr)
        return 2
