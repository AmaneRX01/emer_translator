"""Rewrite administration commands."""
from pathlib import Path
from emt.errors import ToolError
from emt.validation.common import read_json as read
from emt.workflows.plans import channel_in_block, next_task_id, require_role
COMPOSE = "compose"


def add_parsers(sub):
    rewrite = sub.add_parser("rewrite", help="第六阶段重写与规范化计划").add_subparsers(dest="action", required=True)
    rinit = rewrite.add_parser("init", help="登记计划：channels[{id, sources, rewrite, normalize}]、tasks")
    rinit.add_argument("name")
    rinit.add_argument("--plan", type=Path, required=True)
    add = rewrite.add_parser("add-blocks", help="在现有重写计划内追加块，沿用角色、来源和稿件")
    add.add_argument("name")
    add.add_argument("--block", action="append", required=True)
    add.add_argument("--channel", action="append", help="只向指定重写通道追加，可重复")
    status = rewrite.add_parser("status", help="查看各任务交稿状态")
    status.add_argument("name")
    status.add_argument("--verify", action="store_true", help="逐项核对稿件和上游输入的一致性")
    rewrite.add_parser("check", help="全部任务规范化且输入一致；否则退出 1").add_argument("name")


def run(layout, store, args):
    from emt.stages.rewrite import Plan
    if args.action == "add-blocks":
        from emt.database.project_lock import locked
        with locked(store.path):
            plan = Plan(store, COMPOSE)
            channels = {c["id"] for c in plan.data["channels"]}
            chosen = set(args.channel or channels)
            order = {b["id"]: i for i, b in enumerate(store.blocks())}
            if not chosen.issubset(channels) or not set(args.block).issubset(order):
                raise ToolError("请选择已有重写通道及剧情块")
            tasks = list(plan.data["tasks"])
            existing = {(t["channel"], t["block"]) for t in tasks}
            ids = {t["id"] for t in tasks}
            for block in sorted(set(args.block), key=order.__getitem__):
                for cid in sorted(chosen):
                    if (cid, block) not in existing:
                        tasks.append({"id": next_task_id(ids, f"{cid}.{block}"), "channel": cid, "block": block})
            if len(tasks) != len(plan.data["tasks"]):
                store.put_config("rewrite:compose", {**plan.data, "tasks": tasks})
            return {"tasks": len(tasks), "added": len(tasks) - len(plan.data["tasks"])}
    if args.action == "init":
        from emt.database.project_lock import locked
        with locked(store.path):
            plan = read(args.plan)
            if not isinstance(plan, dict):
                raise ToolError("重写计划必须是 JSON 对象")
            channels = plan.get("channels")
            if not isinstance(channels, list) or not channels:
                raise ToolError("channels 必须是非空数组")
            ids = set()
            for c in channels:
                if not isinstance(c, dict) or not c.get("id") or c["id"] in ids or not c.get("sources"):
                    raise ToolError(f"重写项目须有唯一 id 与非空 sources: {c!r}")
                ids.add(c["id"])
                for role in ("rewrite", "normalize"):
                    require_role(store, c.get(role), COMPOSE, role, c["id"])
            # A normalize harness serves one channel per block: its mark and its draft input name no channel.
            for block in {None, *(b for c in channels for b in (c.get("assignments") or {}))}:
                owner = {}
                for c in channels:
                    hid = channel_in_block(c, block).get("normalize")
                    if hid in owner:
                        raise ToolError(f"{owner[hid]} 与 {c['id']} 共用规范化 harness {hid}"
                                        + (f"（块 {block}）" if block else "") + "；每个重写通道须有自己的规范化 harness")
                    owner[hid] = c["id"]
            blocks = {b["id"] for b in store.blocks()}
            tasks = plan.get("tasks")
            if tasks == "auto":
                tasks = [{"id": f"{c['id']}.{b}", "channel": c["id"], "block": b} for c in channels for b in plan.get("blocks", [])]
            if (not isinstance(tasks, list) or not tasks
                    or any(not isinstance(t, dict) or t.get("channel") not in ids or t.get("block") not in blocks for t in tasks)):
                raise ToolError("tasks 必须是非空数组，每项的 channel 与 block 都要存在")
            pairs = [(t["channel"], t["block"]) for t in tasks]
            if len(set(pairs)) != len(pairs) or len({t.get("id") for t in tasks}) != len(tasks):
                raise ToolError("同一重写通道的同一块只能有一个任务，任务 id 不能重复")
            channels = [{k: c[k] for k in ("id", "sources", "rewrite", "normalize", "assignments") if k in c} for c in channels]
            tasks = [{k: t[k] for k in ("id", "channel", "block")} for t in tasks]
            data = {"source_stage": "translate",
                    "checks": plan.get("checks", {}), "channels": channels, "tasks": tasks}
            return {"plan": COMPOSE, "token": store.put_config(f"rewrite:{COMPOSE}", data),
                    "tasks": len(tasks)}
    plan = Plan(store, COMPOSE)
    verify = args.action == "check" or args.verify
    tasks = [{**t, "state": plan.state(t, verify=verify)} for t in plan.tasks()]
    if args.action == "status":
        return {"tasks": tasks}
    pending = [f"{t['id']}: {t['state']}" for t in tasks if t["state"] != "normalized"]
    return {"complete": not pending, "pending": pending}, 1 if pending else 0
