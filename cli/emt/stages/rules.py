"""Rules-stage evidence, context and submission commands."""
from emt.knowledge import evidence
from emt.errors import ToolError
from emt.database import worklist
from emt.stages import Command, Stage, common
from emt.validation.rules import TYPES, STYLE_KINDS, consistency, style


def search(ctx, args):
    query = {"text": args.text, "at": args.at, "type": args.type, "speaker": args.speaker, "regex": args.regex}
    if args.save is not None:
        if args.page != 1:
            raise ToolError("--save 保存完整证据，不能指定其他页")
        hits, version = evidence.save(ctx, args.save, query)
        speakers = ctx.store.speakers()
        return {"saved": args.save, "version": version, "query": query, "truncated": False,
                "hits": [{**h, "speaker_name": common.speaker_name(speakers, h)} for h in hits]}
    problems = evidence.query_problems(query)
    if problems:
        raise ToolError("；".join(problems))
    hits = evidence.run(ctx, query, limit=args.limit + 1, offset=common.page_offset(args))
    return {**common.search_page(ctx, args, hits), "query": query}


def search_args(parser):
    parser.add_argument("text", help="要查找的文字（--regex 时为正则）")
    parser.add_argument("--at", metavar="块", help="只在该块的玩家视野内查找")
    parser.add_argument("--type", help="只看该类型的消息（含 mixed 片段）")
    parser.add_argument("--speaker", metavar="说话人ID", help="只看该说话人（含 mixed 片段）")
    parser.add_argument("--regex", action="store_true", help="按正则查找")
    common.page_args(parser)
    parser.add_argument("--save", metavar="证据名", help=f"保存并显示全部命中，不分页（不超过 {evidence.MAX_ROWS} 行）")


def search_text(data):
    text = common.search_text(data)
    if data.get("saved"):
        text += f"\n已保存为搜索证据 {data['saved']}（{len(data['hits'])} 行）"
    return text


def evidence_list(ctx, args):
    return {"evidence": [{"name": a["key"], **a["content"]}
                         for a in ctx.store.artifacts(ctx.harness["id"], evidence.KIND)]}


def evidence_text(data):
    return "\n".join(f"{e['name']} | {e['text']} | at={e.get('at') or '-'} type={e.get('type') or '-'} "
                     f"speaker={e.get('speaker') or '-'} regex={bool(e.get('regex'))} | {e['total']} 行"
                     for e in data["evidence"]) or "（尚无搜索证据）"


def _origin(ctx):
    if not ctx.origin:
        raise ToolError("本 harness 没有登记延续的阅读 harness")
    return ctx.origin


def summaries(ctx, args):
    readings = {a["key"]: a["content"] for a in ctx.store.artifacts(_origin(ctx), "reading")}
    return {"from": ctx.origin, "summaries": [
        {"block": b["id"], "chapter": b.get("chapter"), "summary": readings[b["id"]]["summary"],
         "refs": readings[b["id"]]["refs"], "findings": readings[b["id"]]["findings"]}
        for b in ctx.store.blocks() if b["id"] in readings]}


def summaries_text(data):
    lines = []
    for s in data["summaries"]:
        lines.append(f"{s['block']} | {s['chapter'] or '-'} | {s['summary']}（{' '.join(s['refs'])}）")
        lines += [f"    - [{f['kind']}/{f['status']}] {f['note']}（{' '.join(f['refs'])}）"
                  + (f"「{f['quote']}」" if f.get("quote") else "") for f in s["findings"]]
    return "\n".join(lines) or "（没有梗概）"


def my_world(ctx, args):
    worlds = ctx.store.artifacts(_origin(ctx), "world")
    if args.topic:
        worlds = [w for w in worlds if w["key"] == args.topic]
        if not worlds:
            raise ToolError(f"没有 world 主题 {args.topic}")
    return {"from": ctx.origin, "world": [w["content"] for w in worlds]}


def my_world_args(parser):
    parser.add_argument("topic", nargs="?", help="主题；省略则列出全部")


def my_world_text(data):
    lines = []
    for w in data["world"]:
        lines.append(f"## {w['topic']} {w['title']}")
        lines += [f"- [{e['status']}] {e['note']}（{' '.join(e['refs'])}）" for e in w["entries"]]
    return "\n".join(lines) or "（没有 world）"


def status(ctx, args):
    mine = ctx.store.artifacts(ctx.harness["id"])
    types = {t: sorted(a["key"] for a in mine if a["kind"] == "consistency" and a["content"]["type"] == t) for t in TYPES}
    styles = {k: sorted(a["key"] for a in mine if a["kind"] == "style" and a["content"]["kind"] == k) for k in STYLE_KINDS}
    grounded = any(e.get("refs") for a in mine if a["kind"] == "style" and a["content"]["kind"] == "translation"
                   for e in a["content"]["entries"])
    missing = [f"consistency:{t}" for t, v in types.items() if not v] + [f"style:{k}" for k, v in styles.items() if not v]
    if styles["translation"] and not grounded:
        missing.append("translation 风格至少要有一条带原文 refs 的条目")
    pending = worklist.pending(ctx.store, ctx.harness["id"])
    return {"consistency": types, "style": styles, "evidence": sum(a["kind"] == evidence.KIND for a in mine),
            "missing": missing, "pending": pending, "complete": not missing and not pending}


def status_text(data):
    lines = [f"consistency {t}: {' '.join(v) or '（无）'}" for t, v in data["consistency"].items()]
    lines += [f"style {k}: {' '.join(v) or '（无）'}" for k, v in data["style"].items()]
    lines.append(f"搜索证据 {data['evidence']} 份")
    lines.extend(worklist.list_text(data["pending"]))
    if data["missing"]:
        lines.append("尚缺：" + "；".join(data["missing"]))
    if data["complete"]:
        lines.append("本阶段交付齐全")
    return "\n".join(lines)


def finish_block(ctx, args):
    """A new block can change several rules, or none. Record that judgment explicitly."""
    if not args.note.strip():
        raise ToolError("请说明本块涉及哪些规则或为何沿用原规则")
    owner = ctx.harness["id"]
    with ctx.store.tx(ctx.actor, "rules.check", args.block, {"note": args.note, "harness": owner}) as c:
        scope = ctx.store.harness(ctx.origin)["data"].get("scope")
        if (scope is None or args.block in scope) and ctx.store.artifact(ctx.origin, "reading", args.block) is None:
            raise ToolError("来源阅读 harness 尚未提交本块梗概")
        done = c.execute("DELETE FROM work_item WHERE owner=? AND kind='check-block' AND key=? AND ticket=?",
                         (owner, args.block, args.ticket))
        if not done.rowcount:
            raise ToolError("该待办已变化或已完成，请重新查看 status")
    return {"block": args.block, "checked": True}


def finish_block_args(parser):
    parser.add_argument("block")
    parser.add_argument("--ticket", type=int, required=True, help="status 中本项的 ticket")
    parser.add_argument("--note", required=True)


STAGE = Stage(
    number=3,
    name="rules",
    command="rules",
    title="一致性与风格",
    continues="reading",
    commands={**common.pick("brief", "meta", "blocks", "block", "speakers", "chapters", "choices", "graph"),
              "search": Command("查找原文；--save 把查询保存为搜索证据", search, search_args, search_text),
              "evidence": Command("本 harness 保存的搜索证据", evidence_list, text=evidence_text),
              "summaries": Command("所延续的阅读 harness 的全部梗概", summaries, text=summaries_text),
              "my-world": Command("所延续的阅读 harness 的私有 world", my_world, my_world_args, my_world_text),
              "submit": common.COMMANDS["submit"],
              "finish-block": Command("登记追加块的规则复核结论", finish_block, finish_block_args,
                                      lambda d: f"已登记 {d['block']} 的规则复核"),
              "status": Command("四类约束与两类风格的交付情况", status, text=status_text)},
    kinds={"consistency": consistency, "style": style},
    settings={"evidence_max_rows": evidence.MAX_ROWS},
    originals_only=True,
)
