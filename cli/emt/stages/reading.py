"""Reading-stage commands and context assembly."""
from types import SimpleNamespace

from emt.stages import Command, Stage, common
from emt.database import worklist
from emt.database.project_lock import locked
from emt.documents import guides
from emt.errors import ToolError
from emt.validation.reading import reading, world, SUMMARY_MAX_CHARS
from emt.workflows import readers

def own_readings(ctx):
    return {a["key"]: a["content"] for a in ctx.store.artifacts(ctx.harness["id"], "reading")}


def context(ctx, args):
    if args.path:
        readers.require_block(scoped_path(ctx, args.path)["blocks"], args.block)
    earlier = predecessors(ctx, args.block)
    readings = own_readings(ctx)
    return readers.context(ctx.store, args, earlier, {b: r["summary"] for b, r in readings.items()},
                           show_missing=bool(args.path))


def in_scope(ctx):
    """The original-work blocks this harness reads: its ``--block`` scope, else all of them."""
    scope = ctx.harness["data"].get("scope")
    return [b for b in common.source_blocks(ctx) if scope is None or b["id"] in scope]


def scope_ids(ctx):
    return [b["id"] for b in in_scope(ctx)]


def plan(ctx, args):
    paths, problems = readers.plan_paths(ctx.store, scope_ids(ctx), "阅读范围")
    if problems:
        return {"paths": [], "problems": problems}, 1
    return {"paths": readers.with_progress(ctx.store, paths, own_readings(ctx)), "problems": [], "all": args.all}


def plan_text(data):
    return "\n".join(readers.plan_lines(data)) or "（没有阅读路径）"


def scoped_path(ctx, path_id):
    return readers.selected_path(readers.checked_paths(ctx.store, scope_ids(ctx), "阅读范围"), path_id)


def predecessors(ctx, bid):
    return [before for before in common.horizon(ctx, bid) if before != bid]


def require_ready(ctx, bid, readings):
    if missing := [before for before in predecessors(ctx, bid) if before not in readings]:
        raise ToolError(f"{bid} 等待可见前文梗概：{' '.join(missing)}")


def read(ctx, args):
    paths = [scoped_path(ctx, args.path)] if args.path else readers.checked_paths(ctx.store, scope_ids(ctx), "阅读范围")
    readings = own_readings(ctx)
    bid = args.block
    if bid is None:
        pending = [p for p in readers.with_progress(ctx.store, paths, readings) if p["next"] is not None]
        if not pending:
            return {"done": True}
        bid = next((p for p in pending if not p["waiting_for"]), pending[0])["next"]
    readers.require_block({block for path in paths for block in path["blocks"]}, bid)
    if bid in readings:
        return {"already_read": True, "id": bid, "summary": readings[bid]["summary"]}
    require_ready(ctx, bid, readings)
    return common.block(ctx, SimpleNamespace(block=bid))


def read_text(data):
    if data.get("done"):
        return "本次分派的块都已写梗概。"
    if data.get("already_read"):
        return f"{data['id']} 已读\n{data['summary']}"
    return common.block_text(data)


def brief(ctx, args):
    if args.path:
        path = scoped_path(ctx, args.path)
        if not args.block:
            return {"block": None, "tags": [], "briefing": guides.brief(ctx.store, ctx.stage.name, ctx.stage.role, None, set())}
        readers.require_block(path["blocks"], args.block)
        require_ready(ctx, args.block, own_readings(ctx))
    return common.brief(ctx, args)


def submit(ctx, args):
    if not args.path:
        return common.submit(ctx, args)
    if args.kind != "reading":
        raise ToolError("子会话只提交 reading；world 由主 Agent 汇总提交")
    content = common.read_submission(ctx, args.file)
    bid = content.get("block") if isinstance(content, dict) else None
    with locked(ctx.store.path):
        path = scoped_path(ctx, args.path)
        if isinstance(bid, str) and bid:
            readers.require_block(path["blocks"], bid)
            readings = own_readings(ctx)
            if bid in readings:
                if readings[bid] != content:
                    raise ToolError(f"{bid} 已有梗概，子会话不重交")
                artifact = ctx.store.artifact(ctx.harness["id"], "reading", bid)
                return {"accepted": True, "kind": "reading", "key": bid, "record": artifact["id"]}
            require_ready(ctx, bid, readings)
        return common.submit_content(ctx, "reading", content)


def read_args(parser):
    parser.add_argument("block", nargs="?", help="缺省为下一个还没写梗概的块")
    readers.path_arg(parser)


def submit_args(parser):
    common.submit_args(parser)
    readers.path_arg(parser)


def summaries(ctx, args):
    readings = own_readings(ctx)
    blocks = in_scope(ctx)
    missing = [b["id"] for b in blocks if b["id"] not in readings]
    if missing:
        return {"complete": False, "missing": missing}, 1
    result = {"complete": True, "summaries": [], "findings": []}
    if args.all and (args.page != 1 or args.limit != common.PAGE_SIZE):
        raise ToolError("--all 不与分页参数合用")
    start, count = common.page_offset(args), 0
    for block in blocks:
        bid = block["id"]
        reading = readings[bid]
        if args.page == 1:
            result["summaries"].append({"block": bid, "chapter": block.get("chapter"), "summary": reading["summary"]})
        for finding in reading.get("findings", []):
            if args.all or start <= count < start + args.limit:
                result["findings"].append((bid, finding))
            count += 1
    if start and start >= count:
        raise ToolError(f"页码超出范围，共 {count} 条阅读发现")
    if not args.all and start + args.limit < count:
        result["next"] = f"python ./read.py summaries --page {args.page + 1} --limit {args.limit}"
    return result


def summaries_text(data):
    if not data["complete"]:
        return "梗概未齐，缺少：" + " ".join(data["missing"])
    lines = [f"{s['block']} | {s['chapter'] or '-'} | {s['summary']}" for s in data["summaries"]]
    if data["findings"]:
        lines.append("## 阅读发现（整理 world 时核对）")
        for bid, f in data["findings"]:
            quote = f"「{f['quote']}」" if f.get("quote") else ""
            lines.append(f"{bid} [{f['kind']}/{f['status']}] {f['note']}（{' '.join(f['refs'])}）{quote}")
        if data.get("next"):
            lines.append("阅读发现下一页：" + data["next"])
    return "\n".join(lines)


def status(ctx, args):
    readings = own_readings(ctx)
    blocks = [b["id"] for b in in_scope(ctx)]
    worlds = sorted(a["key"] for a in ctx.store.artifacts(ctx.harness["id"], "world", content=False))
    missing = [b for b in blocks if b not in readings]
    pending = worklist.pending(ctx.store, ctx.harness["id"])
    return {"reading": {"submitted": len(blocks) - len(missing), "total": len(blocks), "missing": missing},
            "world": worlds, "pending": pending, "complete": not missing and bool(worlds) and not pending,
            "all": getattr(args, "all", False)}


def status_text(data):
    r = data["reading"]
    missing = readers.block_list(r["missing"], data["all"])
    if not data["all"] and len(r["missing"]) > readers.LIST_BLOCKS:
        missing += "，status --all 展开"
    lines = [f"梗概 {r['submitted']}/{r['total']}" + (f"，未提交 {missing}" if missing else ""),
             f"world {len(data['world'])} 篇" + (f"：{' '.join(data['world'])}" if data["world"] else ""),
             *worklist.list_text(data["pending"], limit=None if data["all"] else readers.LIST_BLOCKS),
             "本阶段交付齐全" if data["complete"] else "本阶段尚未完成"]
    return "\n".join(lines)


STAGE = Stage(
    number=2,
    name="reading",
    command="read",
    title="阅读与理解",
    commands={**common.pick("meta", "blocks", "block", "speakers", "chapters", "choices", "graph"),
              "plan": Command("查看原文阅读路径、已交进度和等待的前文", plan, readers.list_args, plan_text),
              "read": Command("读下一块待交梗概的原文", read, read_args, read_text),
              "brief": Command("查阅本块可见的指导", brief, read_args, common.brief_text),
              "context": Command("查看最近的可见前文梗概，--since 补读，--all 恢复", context,
                                 readers.context_args, readers.context_text),
              "summaries": Command("汇总本目录梗概及分页阅读发现（缺块时退出 1）", summaries,
                                   lambda p: common.page_args(p, allow_all=True), summaries_text),
              "submit": Command("校验并提交本目录内的产物文件", submit, submit_args, common.submit_text),
              "status": Command("梗概覆盖与 world 篇目", status, readers.list_args, status_text)},
    kinds={"reading": reading, "world": world},
    settings={"summary_max_chars": SUMMARY_MAX_CHARS},
    originals_only=True,
)
