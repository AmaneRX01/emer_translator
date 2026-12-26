"""Adaptation (stage 8) administration: the plan of editions and tasks."""
from pathlib import Path
from emt.errors import ToolError
from emt.paths import check_name
from emt.validation.common import read_json as read, strings
from emt.workflows.plans import next_task_id, require_role
ADAPT = "adapt"


def add_parsers(sub):
    adapt = sub.add_parser("adapt", help="第八阶段改写：原作改写成同语言的新版本").add_subparsers(dest="action", required=True)
    init = adapt.add_parser("init", help="登记计划：editions[{id, rewrite, normalize}]、tasks[{id, edition, blocks}] 或 \"auto\"")
    init.add_argument("name")
    init.add_argument("--plan", type=Path, required=True)
    add = adapt.add_parser("add-blocks", help="向改写计划追加任务：每个原作块一个任务")
    add.add_argument("name")
    add.add_argument("--block", action="append", required=True)
    add.add_argument("--edition", action="append", help="只向指定版本追加，可重复")
    for action, text in (("status", "各任务状态与孤立的改写块"), ("check", "全部任务整理通过且没有孤立的改写块；否则退出 1"),
                         ("prune", "排除孤立的改写块（计划变更或原作块被排除后遗留的块）")):
        adapt.add_parser(action, help=text).add_argument("name")


def _check_tasks(tasks, editions, originals):
    if not isinstance(tasks, list) or not tasks:
        raise ToolError("tasks 必须是非空数组")
    ids, covered = set(), set()
    for t in tasks:
        if (not isinstance(t, dict) or not t.get("id") or not isinstance(t.get("edition"), str) or t["edition"] not in editions
                or not strings(t.get("blocks")) or not t["blocks"]):
            raise ToolError(f"任务须有 id、已登记的 edition 与非空的原作块 id 数组 blocks: {t!r}")
        check_name(t["id"], "任务 id")
        if t["id"] in ids:  # unique across editions: a harness serving several editions addresses tasks by id
            raise ToolError(f"任务 id 重复: {t['id']}")
        ids.add(t["id"])
        for block in t["blocks"]:
            if block not in originals:
                raise ToolError(f"{t['id']}: {block} 不是原作剧情块")
            if (t["edition"], block) in covered:
                raise ToolError(f"{t['id']}: 块 {block} 已在本版本的另一个任务里")
            covered.add((t["edition"], block))


def run(layout, store, args):
    from emt.stages.adapt import Plan
    if args.action == "init":
        from emt.database.project_lock import locked
        with locked(store.path):
            plan = read(args.plan)
            if not isinstance(plan, dict):
                raise ToolError("计划必须是 JSON 对象")
            editions = plan.get("editions")
            if not isinstance(editions, list) or not editions:
                raise ToolError("editions 必须是非空数组")
            ids = []
            for e in editions:
                if not isinstance(e, dict) or e.get("id") in ids:
                    raise ToolError(f"版本须有唯一 id: {e!r}")
                check_name(e.get("id"), "版本 id")
                ids.append(e["id"])
                for role in ("rewrite", "normalize"):
                    require_role(store, e.get(role), ADAPT, role, e["id"])
            tasks = plan.get("tasks")
            if tasks == "auto":
                blocks = plan.get("blocks")
                if not strings(blocks):
                    raise ToolError("tasks 为 \"auto\" 时 blocks 必须是原作剧情块 id 数组")
                tasks = [{"id": f"{e}.{b}", "edition": e, "blocks": [b]} for e in ids for b in blocks]
            _check_tasks(tasks, set(ids), {b["id"] for b in store.blocks(None)})
            data = {"editions": [{k: e[k] for k in ("id", "rewrite", "normalize")} for e in editions],
                    "tasks": [{k: t[k] for k in ("id", "edition", "blocks")} for t in tasks]}
            return {"plan": ADAPT, "token": store.put_config(f"adapt:{ADAPT}", data), "tasks": len(tasks)}
    if args.action == "add-blocks":
        from emt.database.project_lock import locked
        with locked(store.path):
            plan = Plan(store)
            editions = [e["id"] for e in plan.data["editions"]]
            chosen = args.edition or editions
            order = {b["id"]: i for i, b in enumerate(store.blocks(None))}
            if not set(chosen) <= set(editions) or not set(args.block) <= set(order):
                raise ToolError("请选择已登记的版本及原作剧情块")
            tasks = list(plan.data["tasks"])
            covered = {(t["edition"], b) for t in tasks for b in t["blocks"]}
            ids = {t["id"] for t in tasks}
            # Task ids are names (check_name): "_" rather than the "+" of rewrite and loop tasks.
            added = [{"id": next_task_id(ids, f"{eid}.{block}", "_"), "edition": eid, "blocks": [block]}
                     for block in sorted(set(args.block), key=order.__getitem__) for eid in chosen if (eid, block) not in covered]
            # Only the new tasks: stored tasks on excluded originals are left to orphan handling (status, prune).
            if added:
                _check_tasks(added, set(editions), set(order))
                store.put_config(f"adapt:{ADAPT}", {**plan.data, "tasks": tasks + added})
            return {"tasks": len(tasks) + len(added), "added": len(added)}
    if args.action == "prune":
        from emt.stages.adapt import prune
        return {"excluded": prune(store, "admin")}
    report = Plan(store).report()
    if args.action == "status":
        return report
    return {"complete": report["complete"], "pending": report["pending"]}, 0 if report["complete"] else 1
