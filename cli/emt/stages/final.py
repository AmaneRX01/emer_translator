"""Stage 7 review: the four classes of marks on the text under review, then the user's decisions.

Configuration ``purify:review``::

    {"blocks": [...all...], "core": "rewrite:argon", "alternatives": [...],
     "overrides": {"s0008": "channel:prod-son"}, "checks": {...}}

The text under review for a row is its current decision, else the block's override track, else the core.
Marks reference texts by id and compare their content hashes:

* class 1 ``cross``      Chinese versions compared with each other (role cross);
* class 2 ``semantic``   against the Japanese: meaning (role semantic);
* class 3 ``structure``  against the Japanese: lines, quotes, layout (role structure);
* class 4 ``synopsis``   a Chinese-only reader's synopsis against the project synopsis (roles reader, synopsis).
"""
from __future__ import annotations

from emt.documents import guides
from emt.errors import ToolError
from emt.database import records, translations
from emt.database.project_lock import locked
from emt.stages import Command, Role, Stage, common, purify, synopsis
from emt.stages.purify import file_args, labeled, purify_of as final_of, reply_text, row_problems
from emt.workflows import readers

PART_ROWS = 80


# ---- audits against the Japanese (classes 2 and 3) ----------------------------------

def audit_packet(kind):
    def run(ctx, args):
        p = final_of(ctx)
        if args.block not in p.blocks:
            raise ToolError(f"{args.block} 不在本阶段范围内")
        base = p.base(args.block)
        speakers = ctx.store.speakers()
        chosen = set(p.select_rows(args.block, getattr(args, "row", None)))
        rows = [r for r in p.rows(args.block) if r["id"] in base and r["id"] in chosen]
        parts = max(1, -(-len(rows) // PART_ROWS))
        if not 1 <= args.part <= parts:
            raise ToolError(f"本块共 {parts} 页")
        page = rows[(args.part - 1) * PART_ROWS: args.part * PART_ROWS]
        out = {"block": args.block, "part": args.part, "parts": parts,
               "submit": f"python ./{ctx.stage.command}.py submit <文件>",
               "rows": [{"id": r["id"], "speaker": common.speaker_name(speakers, r), "source": r["text"],
                         **({"annotated": common.annotated_text(r)} if r.get("segments") else {}),
                         **({"continuation_of": r["continuation_of"]} if r.get("continuation_of") else {}),
                         "text": base[r["id"]]["body"]} for r in page]}
        if kind == "structure":
            for r in out["rows"]:
                r["source_lines"], r["text_lines"] = r["source"].count("\n") + 1, r["text"].count("\n") + 1
        if args.part == 1:
            out["briefing"] = guides.for_context(ctx, args.block)
        return out
    return run


AUDIT_TITLES = {"semantic": "语义审计", "structure": "结构审计"}


def audit_packet_text(kind):
    def text(data):
        out = [f"# {AUDIT_TITLES[kind]} {data['block']}（第 {data['part']}/{data['parts']} 页，{len(data['rows'])} 行）"]
        if data.get("briefing"):
            out.append("# 翻译指导\n\n" + guides.brief_text(data))
        for r in data["rows"]:
            head = f"## {r['id']}"
            if "annotated" in r:
                head += f" | 混合消息（默认名牌 {r['speaker']}，分段标注不计入原文）"
            elif r["speaker"] != "无名牌":
                head += f" | {r['speaker']}"
            if r.get("continuation_of"):
                head += f" | 续接 {r['continuation_of']}"
            if kind == "structure":
                head += f" | 原文 {r['source_lines']} 行，译文 {r['text_lines']} 行"
            source = r.get("annotated", r["source"])
            out.append("\n".join([head, labeled("原文", source), labeled("译文", r["text"])]))
        if not data["rows"]:
            out.append("（本页没有受审的行）")
        more = f"\n下一页：packet {data['block']} --part {data['part'] + 1}" if data["part"] < data["parts"] else ""
        out.append(f'交稿格式：{{"block":"{data["block"]}","rows":[{{"id":"…","color":"green|yellow|red","reason":"…"}}]}}\n'
                   f"交稿命令：{data['submit']}{more}")
        return "\n\n".join(out)
    return text


def part_args(parser):
    parser.add_argument("block")
    parser.add_argument("--part", type=int, default=1)
    parser.add_argument("--row", action="append", help="只审计指定消息，可重复")


def audit_submit(kind):
    def run(ctx, args):
        data = common.read_submission(ctx, args.file)
        with locked(ctx.store.path):
            p = final_of(ctx)
            if not isinstance(data, dict) or set(data) != {"block", "rows"} or data["block"] not in p.blocks \
                    or not isinstance(data["rows"], list) or not data["rows"]:
                raise ToolError('文件必须是 {"block": "<块>", "rows": [{"id", "color", "reason"}]}（rows 不能为空）')
            base = p.base(data["block"])
            problems = row_problems(data["rows"], ("id", "color", "reason"), lambda r: r["id"], base, "本块受审的行",
                                    complete=False)
            if problems:
                return {"accepted": False, "problems": problems}, 1
            marks = [{"anchor": f"row:{r['id']}", "level": r["color"], "reason": r["reason"],
                      "refs": {"base": base[r["id"]]["id"]}} for r in data["rows"]]
            records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"], marks, kind,
                              [m["anchor"] for m in marks], ctx.actor)
            current = {m["anchor"][4:]: m for m in records.current_marks(
                ctx.store, kind, [f"row:{r}" for r in base], harness=ctx.harness["id"])}
            audited = {r for r, m in current.items() if r in base and records.mark_consistent(ctx.store, m, base[r])}
            missing = sorted(set(base) - audited)
            return {"accepted": True, "block": data["block"], "rows": len(marks), "block_remaining": len(missing)}
    return run


def audit_submit_text(data):
    return reply_text(data, lambda d: f"已入库 {d['block']} 的 {d['rows']} 行；本块尚未审计 {d['block_remaining']} 行")


def audit_role(kind, command, title):
    return Role(command, title, {
        "brief": common.COMMANDS["brief"],
        "status": Command("各块已审与未审的行数", audit_status(kind), text=audit_status_text),
        "packet": Command("一块（分页）的日文与受审中文", audit_packet(kind), part_args, audit_packet_text(kind)),
        "submit": Command('提交一页或一块的审计 {"block", "rows": [{"id", "color", "reason"}]}', audit_submit(kind), file_args,
                          audit_submit_text)})


def audit_status(kind):
    def run(ctx, args):
        from emt.consistency.inputs import prefetch_sources
        p = final_of(ctx)
        all_marks = {m["anchor"][4:]: m for m in records.current_marks(ctx.store, kind, harness=ctx.harness["id"])
                     if m["anchor"].startswith("row:")}
        out = []
        for b in p.blocks:
            base = p.base(b)
            prefetch_sources(ctx.store, list(base))
            marks = {r: all_marks[r] for r in base if r in all_marks}
            current = sum(1 for r, m in marks.items() if records.mark_consistent(ctx.store, m, base[r]))
            out.append({"block": b, "rows": len(base), "audited": current, "stale": len(marks) - current})
        return {"blocks": out}
    return run


def audit_status_text(data):
    return "\n".join(f"{b['block']} | {b['rows']} 行 | 已审 {b['audited']} | 未审 {b['rows'] - b['audited']}"
                     + (f"（其中 {b['stale']} 行因文字更新需重审）" if b["stale"] else "")
                     for b in data["blocks"]) or "（范围内没有块）"


# ---- the Chinese-only reader and the synopsis comparison (class 4) --------------------

def reader_track(ctx):
    return f"reader:{ctx.harness['id']}"


def reader_summaries(ctx, p):
    return ctx.store.current_block_texts(reader_track(ctx), translations.language_of(ctx.store), p.blocks)


def reader_plan(ctx, args):
    p = final_of(ctx)
    paths, problems = readers.plan_paths(ctx.store, p.blocks)
    done = reader_summaries(ctx, p)
    result = {"paths": readers.with_progress(ctx.store, paths, done), "problems": problems, "all": args.all,
              "complete": bool(p.blocks) and set(p.blocks) <= done.keys()}
    return result, int(bool(problems))


HANDOFF_HINT = "全部梗概已交齐。运行 python ./readthrough.py handoff 取得梗概比对入口。"


def reader_plan_text(data):
    out = list(readers.plan_lines(data))
    if data["complete"]:
        out.append(HANDOFF_HINT)
    return "\n".join(out) or "（没有通读路径）"


def reader_handoff(ctx, args):
    p = final_of(ctx)
    done = reader_summaries(ctx, p)
    missing = [bid for bid in p.blocks if bid not in done]
    handoff = synopsis.destination(ctx) if p.blocks and not missing else None
    if handoff and (ctx.dir / "report.md").is_file():
        handoff["report"] = str(ctx.dir / "report.md")
    return {"remaining": missing, "handoff": handoff}


def reader_handoff_text(data):
    handoff = data["handoff"]
    if handoff is None:
        return f"尚缺梗概：{' '.join(data['remaining'])}" if data["remaining"] else "审阅范围内没有块"
    out = ["全部梗概已交齐，请调度端启动梗概比对。"]
    if handoff.get("report"):
        out.append(f"另请用户查阅通读报告（不转发给比对角色）：{handoff['report']}")
    out += [f"比对目录：{t['directory']}" for t in handoff["targets"]]
    if "create_command" in handoff:
        out.append(f"还没有比对角色，先在管理端运行：{handoff['create_command']}")
    out.append(f"开工命令：{handoff['command']}")
    return "\n".join(out)


def reader_state(ctx, p, args):
    path_id = getattr(args, "path", None)
    blocks = p.blocks
    if blocks:
        paths = readers.checked_paths(ctx.store, blocks)
        if path_id:
            blocks = readers.selected_path(paths, path_id)["blocks"]
    elif path_id:
        readers.selected_path([], path_id)
    if args.block is not None:
        readers.require_block(blocks, args.block)

    done = reader_summaries(ctx, p)
    source = readers.source_blocks(ctx.store)
    block = args.block
    if block is None:
        unfinished = [bid for bid in blocks if bid not in done]
        if unfinished and not path_id:
            # Without a path, prefer the first block whose visible predecessors all have summaries.
            block = next((bid for bid in unfinished if done.keys() >= set(source[bid].get("visible") or [])),
                         unfinished[0])
        elif unfinished:
            block = unfinished[0]
    seen = set(source[block].get("visible") or []) if block is not None else set()
    predecessors = [bid for bid in source if bid in seen]
    return {"block": block, "blocks": blocks, "predecessors": predecessors,
            "missing": [bid for bid in predecessors if bid not in done], "summaries": done}


def reader_context(ctx, args):
    state = reader_state(ctx, final_of(ctx), args)
    return readers.context(ctx.store, args, state["predecessors"],
                           {b: r["body"] for b, r in state["summaries"].items()})


def chinese_rows(p, block, speakers):
    base = p.base(block)
    lines = []
    for r in p.rows(block):
        if r["id"] in base:
            # The blind reader gets the translation without attributing a mixed row to just one person.
            name = "无名牌" if r.get("segments") else common.speaker_name(speakers, r)
            lines.append({"id": r["id"], "speaker": None if name == "无名牌" else name, "text": base[r["id"]]["body"]})
    return lines


def read(ctx, args):
    p = final_of(ctx)
    state = reader_state(ctx, p, args)
    block, missing = state["block"], state["missing"]
    if block is None:
        if not p.blocks:
            return {"done": True, "complete": False, "empty": True}
        return {"done": True, "complete": not getattr(args, "path", None)
                and set(p.blocks) <= state["summaries"].keys()}
    if missing:
        raise ToolError(f"只能按顺序往后读：先为前面的块写梗概（{' '.join(missing)}）")
    if getattr(args, "path", None) and block in state["summaries"]:
        return {"block": block, "already_read": True, "summary": state["summaries"][block]["body"]}
    speakers = ctx.store.speakers()
    return {"block": block, "briefing": guides.for_context(ctx, block), "rows": chinese_rows(p, block, speakers)}


def reader_brief(ctx, args):
    if not args.block:
        return {"block": None, "tags": [],
                "briefing": guides.brief(ctx.store, ctx.stage.name, ctx.stage.role, None, set())}
    missing = reader_state(ctx, final_of(ctx), args)["missing"]
    if missing:
        raise ToolError(f"先为可见前文写梗概（{' '.join(missing)}）")
    return common.brief(ctx, args)


def read_args(parser):
    parser.add_argument("block", nargs="?", help="缺省为下一个还没写梗概的块")
    readers.path_arg(parser)


def read_text(data):
    if data.get("done"):
        if data.get("empty"):
            return "审阅范围内没有块。"
        return HANDOFF_HINT if data["complete"] else "本路径的块都已写梗概，向主 Agent 汇报。"
    if data.get("already_read"):
        return f"{data['block']} 已读\n{data['summary']}"
    out = [f"# {data['block']}"]
    if data["briefing"]:
        out.append(guides.brief_text(data) + "\n\n---")
    out.extend(f"【{r['speaker']}】{r['text']}" if r["speaker"] else r["text"] for r in data["rows"])
    return "\n".join(out)


def reader_submit(ctx, args):
    from emt.validation.common import visible_chars
    from emt.validation.reading import SUMMARY_MAX_CHARS
    with locked(ctx.store.path):
        p = final_of(ctx)
        state = reader_state(ctx, p, args)
        missing = state["missing"]
        if missing:
            raise ToolError(f"只能按顺序提交：先为前面的块写梗概（{' '.join(missing)}）")
        body = common.read_text_submission(ctx, args.file).strip()
        if not body:
            return {"accepted": False, "problems": ["梗概为空"]}, 1
        if visible_chars(body) > SUMMARY_MAX_CHARS:
            return {"accepted": False, "problems": [f"梗概有 {visible_chars(body)} 个非空白字符，超过 {SUMMARY_MAX_CHARS}"]}, 1
        if getattr(args, "path", None) and args.block in state["summaries"]:
            if state["summaries"][args.block]["body"] != body:
                raise ToolError(f"{args.block} 已有梗概，子会话不重交")
        else:
            records.put_block_text(ctx.store, ctx.stage.name, ctx.harness["id"], reader_track(ctx), args.block, body, ctx.actor)
        # Only the shared session dispatches the comparison; a path's session reports back to it.
        done = state["summaries"].keys() | {args.block}
        path = getattr(args, "path", None)
        return {"accepted": True, "block": args.block, "path": path,
                "remaining": [bid for bid in state["blocks"] if bid not in done]}


def reader_submit_text(data):
    def accepted(d):
        if d["remaining"]:
            return f"已提交 {d['block']} 的梗概，{'本路径' if d['path'] else ''}还剩 {len(d['remaining'])} 块。"
        return f"已提交 {d['block']} 的梗概。" + ("本路径已交齐，向主 Agent 汇报。" if d["path"] else HANDOFF_HINT)
    return reply_text(data, accepted)


def reader_submit_args(parser):
    parser.add_argument("block")
    parser.add_argument("file")
    readers.path_arg(parser)


def roles():
    out = purify.roles()
    out["semantic"] = audit_role("semantic", "audit-semantic", "语义审计")
    out["structure"] = audit_role("structure", "audit-structure", "结构审计")
    out["reader"] = Role("readthrough", "中文通读", {
        "plan": Command("查看通读路径、已交进度和等待的前文", reader_plan, readers.list_args, reader_plan_text),
        "handoff": Command("查看剩余梗概及通读完成后的比对入口", reader_handoff, text=reader_handoff_text),
        "context": Command("查看最近的可见中文梗概，--since 补读，--all 恢复", reader_context,
                           readers.context_args, readers.context_text),
        "brief": Command("查看本通读任务的指导", reader_brief, read_args, common.brief_text),
        "read": Command("按顺序读下一块（只有中文）", read, read_args, read_text),
        "submit": Command("提交一块的梗概（本目录内的 UTF-8 文本，≤300 字）", reader_submit, reader_submit_args,
                          reader_submit_text)})
    out["synopsis"] = synopsis.role()
    return out


STAGE = Stage(number=7, name="review", command="rebind", title="检查与定稿", commands={}, roles=roles())
