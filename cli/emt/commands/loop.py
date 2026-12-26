"""Loop administration commands."""
from pathlib import Path
from emt.errors import ToolError
from emt.validation.common import read_json as read, strings
from emt.workflows.loop import Loop
from emt.workflows.plans import next_task_id
STAGE = "translate"


def add_parsers(sub):
    from emt.stages.channel import CHANNEL_COMMANDS
    loop = sub.add_parser("loop", help="第五阶段翻译清单和通道").add_subparsers(dest="action", required=True)
    work = loop.add_parser("work", help="外层调度指定翻译通道")
    work.add_argument("name", help="项目")
    work.add_argument("harness", help="翻译通道 ID")
    ops = work.add_subparsers(dest="operation", required=True)
    for name, command in CHANNEL_COMMANDS.items():
        parser = ops.add_parser(name, help=command.help)
        command.args(parser)
        parser.add_argument("--json", action="store_true", help="输出结构化结果")
    init = loop.add_parser("init", help="登记循环：tasks（数组或 \"all\"）、checks")
    init.add_argument("name")
    init.add_argument("--plan", type=Path, required=True)
    add = loop.add_parser("add-blocks", help="开始翻译或向当前翻译计划追加块，保留通道和已提交译文")
    add.add_argument("name")
    add.add_argument("--block", action="append", required=True)
    remove = loop.add_parser("remove-blocks", help="从翻译计划移除块，保留已提交译文")
    remove.add_argument("name")
    remove.add_argument("--block", action="append", required=True)
    redo = loop.add_parser("retranslate", help="撤下一个通道的块译文，把该块交回通道重翻")
    redo.add_argument("name")
    redo.add_argument("--block", required=True)
    redo.add_argument("--channel", required=True)
    redo.add_argument("--expected", help="要撤下的当前译文编号")
    ch = loop.add_parser("channel", help="登记或修改一个翻译通道（须是该阶段的 harness）")
    ch.add_argument("name")
    ch.add_argument("harness")
    ch.add_argument("--model", default="")
    ch.add_argument("--allow", action="append", metavar="标签", help="接受的内容标签，可重复；不写为不接受任何内容标签")
    ch.add_argument("--allow-all", action="store_true", help="接受全部标签")
    ch.add_argument("--only", action="append", metavar="标签", help="只翻译带这些标签的块，其余只作语境")
    ch.add_argument("--remove", action="store_true")
    for action, text in (("status", "各通道进度与审核区"), ("check", "收敛判定；未收敛退出 1")):
        loop.add_parser(action, help=text).add_argument("name")


def run(layout, store, args):
    if args.action == "work":
        from emt.stages import Context, channel
        reg = store.harness(args.harness)
        if not reg or reg["stage"] != STAGE or reg["status"] != "active":
            raise ToolError("需要已启用的翻译 harness")
        if Path(reg["path"]) != layout.harness(args.name, channel.STAGE.folder, args.harness).resolve():
            raise ToolError("通道目录与当前项目位置不符")
        ctx = Context(layout, args.name, store, reg, channel.STAGE)
        command = channel.CHANNEL_COMMANDS[args.operation]
        result = command.run(ctx, args)
        if args.json or command.text is None:
            return result
        data, code = result if isinstance(result, tuple) else (result, 0)
        return command.text(data), code
    if args.action in ("init", "channel", "add-blocks", "remove-blocks", "retranslate"):
        from emt.database.project_lock import locked
        with locked(store.path):
            return loop_command(store, args)
    return loop_command(store, args)


def loop_command(store, args):
    key = f"loop:{STAGE}"
    from emt.stages.binding_review import require_review
    loop = Loop(store)
    if args.action == "add-blocks":
        blocks = {b["id"]: i for i, b in enumerate(store.blocks())}
        if not isinstance(args.block, list) or not args.block or any(not isinstance(b, str) or b not in blocks for b in args.block):
            raise ToolError("请选择已有剧情块")
        data = dict(loop.config or {"tasks": [], "channels": {}, "checks": {}, "confirmed": {}})
        existing = {t["block"] for t in data["tasks"]}
        new = sorted(set(args.block) - existing, key=blocks.__getitem__)
        if new:
            loop.require_admission(existing | set(new))
            require_review(store, existing | set(new))
            tasks = list(data["tasks"])
            used = {t["id"] for t in tasks if "id" in t}
            tasks += [{"id": next_task_id(used, block), "block": block} for block in new]
            data["tasks"] = sorted(tasks, key=lambda t: blocks.get(t["block"], len(blocks)))
            store.put_config(key, data)
        return {"added": new, "total": len(data["tasks"])}
    if args.action == "init":
        plan = read(args.plan)
        if not isinstance(plan, dict):
            raise ToolError("循环计划必须是 JSON 对象")
        blocks = {b["id"]: b for b in store.blocks()}
        tasks = plan.get("tasks")
        if tasks == "all":
            tasks = [{"id": b, "block": b} for b in blocks]
        if not isinstance(tasks, list) or not tasks:
            raise ToolError('tasks 必须是非空数组或 "all"')
        order = {b: i for i, b in enumerate(blocks)}
        used_ids = set()
        for t in tasks:
            if not isinstance(t, dict) or t.get("block") not in blocks:
                raise ToolError(f"任务的 block 不是已有剧情块: {t!r}")
            tid = t.get("id")
            if tid is not None and (not isinstance(tid, str) or not tid or tid in used_ids):
                raise ToolError(f"任务 id 无效或重复: {tid!r}")
            if tid is not None:
                used_ids.add(tid)
        if len({t["block"] for t in tasks}) != len(tasks):
            raise ToolError("任务的块不能重复")
        loop.require_admission(t["block"] for t in tasks)
        require_review(store, {t["block"] for t in tasks})
        data = {"tasks": sorted(tasks, key=lambda t: order[t["block"]]),
                "checks": plan.get("checks", {}), "channels": (loop.config or {}).get("channels", {}), "confirmed": plan.get("confirmed", {})}
        return {"loop": STAGE, "token": store.put_config(key, data), "tasks": len(data["tasks"])}
    loop.require()
    if args.action == "retranslate":
        return loop.retranslate(args.channel, args.block, args.expected)
    data = dict(loop.config)
    if args.action == "remove-blocks":
        if not args.block or not strings(args.block):
            raise ToolError("请选择要移除的翻译块")
        selected = set(args.block)
        removed = [t["block"] for t in data["tasks"] if t["block"] in selected]
        if removed:
            data["tasks"] = [t for t in data["tasks"] if t["block"] not in selected]
            store.put_config(key, data)
        return {"removed": removed, "total": len(data["tasks"])}
    if args.action == "channel":
        reg = store.harness(args.harness)
        if reg is None or reg["stage"] != STAGE:
            raise ToolError(f"{args.harness} 不是 {STAGE} 阶段的 harness")
        channels = dict(data.get("channels") or {})
        if args.remove:
            channels.pop(args.harness, None)
        else:
            channels[args.harness] = {**channels.get(args.harness, {}), "model": args.model,
                                      "allowed_tags": None if args.allow_all else (args.allow or []),
                                      "only_tags": args.only}
        data["channels"] = channels
        store.put_config(key, data)
        return {"channels": channels}
    channels = list(data.get("channels") or {})
    if args.action == "status":
        result = {"channels": {h: loop.progress(h) for h in channels},
                  "board": {s: sum(i["status"] == s for i in loop.items()) for s in ("open", "resolved", "dismissed")}}
        if problems := loop.admission_problems():
            result["admission_problems"] = problems
        return result
    problems = loop.convergence(channels)
    return {"converged": not problems, "problems": problems}, 1 if problems else 0
