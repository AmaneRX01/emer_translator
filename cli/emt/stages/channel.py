"""Translation-channel commands of stage 5 translate.

A channel is a harness registered in the stage's loop. Blocks open in task order; reading is limited
to opened blocks and their horizons; shared knowledge is filtered from the current project data.
"""
from __future__ import annotations

from uuid import uuid4

from emt.documents import files, guides, catalog as docs
from emt.database.project_lock import locked
from emt.knowledge import view as knowledge_view
from emt.errors import ToolError
from emt.workflows.loop import Loop, track, visible_board
from emt.consistency.inputs import (block_data, block_rows, effective, memo, packet_context, prefetch_sources,
                                    source_signature, value_signature)
from emt.database import records
from emt.database.translations import language_of
from emt import translation_terms
from emt.translation_terms import context_view, display_context, present_rows
from emt.stages import Command, Stage, common


def loop_of(ctx):
    loop = Loop(ctx.store).require()
    if loop.channel(ctx.harness["id"]) is None:
        raise ToolError("本目录尚未登记为本循环的翻译通道（python cli/emt.py loop channel）")
    return loop


def decided_texts(store, rows):
    """{row: body} of the user's current decisions on rows."""
    decided = records.current_decisions(store, [f"row:{r}" for r in rows])
    ids = [d["text"] for d in decided.values()]
    bodies = dict(store.conn.execute(f"SELECT id, body FROM text WHERE id IN ({','.join('?' * len(ids))})", ids)) if ids else {}
    return {anchor[4:]: bodies[d["text"]] for anchor, d in decided.items()}


def context(ctx, args):
    data = packet(ctx, args.block)
    return {"block": data["block"]["id"], "near": data["near"], "synopsis": data["synopsis"]}


def _seen_block(ctx, loop, block, what="读取"):
    loop.require_admission()
    if block not in loop.seen(ctx.harness["id"]):
        raise ToolError(f"块 {block} 不在本通道已开放的视野内，不能{what}")


def status(ctx, args):
    loop = loop_of(ctx)
    data = loop.progress(ctx.harness["id"])
    if problems := loop.admission_problems():
        data["admission_problems"] = problems
        data["current"] = None
    return data


def status_text(data):
    lines = [f"模式 {data['mode']}，当前块 {data['current'] or '无'}"]
    lines.extend(f"翻译准入待处理：{problem}" for problem in data.get("admission_problems", ()))
    for t in data["tasks"]:
        extra = f"（缺 {t['missing']} 行）" if t.get("missing") else ""
        extra += f"（待复核 {len(t['stale'])} 行）" if t.get("stale") else ""
        lines.append(f"{t['block']} {t.get('label') or ''} | {t['state']}{extra}")
    return "\n".join(lines)


def _rows_view(rows, speakers, own=None, confirmed=None):
    out = []
    for r in rows:
        row = {k: r[k] for k in ("id", "type", "speaker_id", "text", "translatable", "continuation_of", "segments") if k in r}
        row["speaker_name"] = common.speaker_name(speakers, r)
        if own and r["id"] in own:
            row["own_translation"] = own[r["id"]]["body"]
        if confirmed and r["id"] in confirmed:
            row["confirmed_target"] = confirmed[r["id"]]
        out.append(row)
    return out


def translation_block(ctx, block):
    loop, hid = loop_of(ctx), ctx.harness["id"]
    loop.require_admission()
    block = block or loop.progress(hid)["current"]
    if block is None:
        raise ToolError("全部块已通过；校验时用 packet <块> 指定")
    if block not in loop.blocks or block not in loop.progress(hid)["opened"]:
        raise ToolError(f"块 {block} 还没有向本通道开放")
    if block in loop.confirmed():
        raise ToolError(f"块 {block} 已由用户确认定稿，不再翻译")
    if loop.accepts(hid, block) != "translate":
        raise ToolError(f"块 {block} 本通道不接（{loop.accepts(hid, block)}）")
    return block


def packet(ctx, block, signatures=None, markers=None, drafts=None, material=None, *, present=True):
    block = translation_block(ctx, block)
    loop, hid = loop_of(ctx), ctx.harness["id"]
    horizon = loop.horizon(hid, block)
    knowing = loop.knowing(hid, block)
    view = knowledge_view.View(ctx.store, knowing, include_origins=False)
    near, summarized = packet_context(ctx.store, block, horizon[:-1])
    speakers = memo(ctx.store, "speakers", ctx.store.speakers)
    rows = block_rows(ctx.store, block)
    prior_ids = [r["id"] for prior in near.values() for r in prior]
    own = records.current_texts(ctx.store, track(hid), [r["id"] for r in rows] + prior_ids)
    confirmed = decided_texts(ctx.store, prior_ids)
    language = language_of(ctx.store)
    # The packet shows exactly the inputs its signatures cover.
    prefetch_sources(ctx.store, (r["id"] for r in rows if r.get("translatable", True)))
    selected = {r["id"]: effective(ctx.store, r["id"], language, ctx.stage.name, hid) for r in rows if r.get("translatable", True)}
    if signatures is not None:
        signatures.update({rid: {"source_signature": source_signature(ctx.store, rid), "input_signature": value_signature(v)}
                           for rid, v in selected.items()})
    chosen = {part: {k for value in selected.values() for k in value[part]} for part in ("terms", "rules")}
    data = {
        "block": ctx.store.block(block), "task": next(t for t in loop.tasks if t["block"] == block),
        "target_language": language,
        "tags": guides.focus(ctx.store, block),
        "briefing": guides.brief(ctx.store, ctx.stage.name, ctx.stage.role, block, knowing, include_origins=False),
        "binding_policy": "ignore" if guides.binding_ignored(ctx.store, block) else "enforce",
        "source": _rows_view(rows, speakers, own),
        "near": [{"block": b, "rows": _rows_view(prior, speakers, own, confirmed),
                  **({"partial": True} if len(prior) < block_data(ctx.store, b)["row_count"] else {})}
                 for b, prior in near.items()],
        "synopsis": [{"block": b, "summary": (view.synopsis(b) or {}).get("summary") or "（项目梗概缺失）"}
                     for b in summarized],
        "glossary": [t for k, t in view.terms().items() if k in chosen["terms"]],
        "rules": [rule_for_rows(r, k, selected) for k, r in view.entries("rule").items() if k in chosen["rules"]],
        "board": [{"id": i["id"], "anchor": i["anchor"], "title": i["title"], "resolution": i["resolution"],
                   "rows": i["data"].get("rows", [])}
                  for i in visible_board(loop, {block}) if i["status"] == "resolved"],
    }
    if drafts is not None:
        drafts.update({r["id"]: r["own_translation"] for r in data["source"] if "own_translation" in r})
    if material is not None:
        material.update(data)
    if not present:
        return data
    terms = translation_terms.presentation_terms(ctx)
    if terms.source:
        # Mask source quotes, prior targets and user prose while keeping IDs, commands and routing intact.
        data = display_context(terms, data)
        mappings = markers if markers is not None else {}
        vocabulary = {}
        data["source"] = present_rows(terms, data["source"], mappings, vocabulary)
        if vocabulary:
            data["emt"] = vocabulary
        for r in data["source"]:
            rid = r["id"]
            if rid in own and rid in mappings:
                r["own_translation"] = translation_terms.marked_view(ctx.store, own[rid], terms, mappings[rid])
        for prior in data["near"]:
            prior["rows"] = present_rows(terms, prior["rows"])
    return data


def rule_for_rows(rule, key, selected):
    result = {k: rule[k] for k in ("id", "type", "scope", "note", "concept", "variants", "reveal", "target") if k in rule}
    relevant = [rid for rid, values in selected.items() if key in values["rules"]]
    if len(relevant) != len(selected):
        result["rows"] = relevant
    if "members" in rule:
        result["members"] = [m for m in rule["members"] if m["id"] in selected]
    bound = [rid for rid in relevant if selected[rid]["rules"][key].get("binding")]
    if bound:
        result["binding_rows"] = bound
    return result


TARGET_STATUS = {"binding": "定文", "provisional": "暂定"}
RULE_LABELS = {"exact_repetition": "逐字复现", "difference_protection": "差异保护",
               "concept_consistency": "概念一致", "information_reveal": "信息揭示", "fixed_term": "固定译名"}


def reveal_text(reveal):
    parts = [f"{label} {value if isinstance(value, str) else '、'.join(value)}"
             for key, label in (("after", "揭示于"), ("routes", "路线"), ("characters", "角色")) if (value := reveal.get(key))]
    if reveal.get("condition"):
        parts.append(str(reveal["condition"]))
    return "；".join(parts)


def rule_lines(rule):
    label = RULE_LABELS.get(rule.get("type"))
    yield f"【{label}】{rule['note']}" if label and label != rule["note"] else rule["note"]
    if rule.get("scope"):
        yield f"    适用范围：{rule['scope']}"
    if rule.get("rows"):
        yield "    适用行：" + " ".join(rule["rows"])
    if rule.get("concept"):
        yield f"    概念：{rule['concept']}"
    if rule.get("variants"):
        yield "    变体：" + "、".join(rule["variants"])
    if rule.get("members"):
        yield "    相关原文：" + " ".join(f"{m['id']}「{m['quote']}」" for m in rule["members"])
    if isinstance(rule.get("reveal"), dict) and (text := reveal_text(rule["reveal"])):
        yield f"    揭示条件：{text}"
    target = rule.get("target")
    if isinstance(target, dict) and target.get("text"):
        rows = f"（{' '.join(rule['binding_rows'])}）" if rule.get("binding_rows") else ""
        yield f"    {TARGET_STATUS.get(target.get('status'), '措辞')}{rows}：{target['text']}"


def packet_args(parser):
    parser.add_argument("block", nargs="?", help="缺省为当前块")
    parser.add_argument("--section", choices=("tags", "briefing", "source", "near", "synopsis", "glossary", "rules", "board"),
                        help="只输出一节")


def run_packet(ctx, args):
    data = packet(ctx, args.block)
    return {args.section: data[args.section]} if args.section else data


def dispatch_snapshot(ctx, block, *, present=True):
    signatures, mappings, drafts, material = {}, {}, {}, {}
    data = packet(ctx, block, signatures, mappings, drafts, material, present=present)
    # A retry may already have written the worker's own reply. Compare its previous draft separately.
    source = [{k: v for k, v in r.items() if k != "own_translation"} for r in material["source"]]
    snapshot = {"block": data["block"]["id"], "rows": signatures, "drafts": drafts,
                "withdrawal": records.block_withdrawal(ctx.store, track(ctx.harness["id"]), data["block"]["id"],
                                                       data["target_language"]),
                "material": value_signature(packet_text({**material, "source": source}))}
    if mappings:
        snapshot["substitutions"] = mappings
    if data.get("emt"):
        terms = translation_terms.presentation_terms(ctx)
        snapshot["terms"] = [terms.entries[terms.canonical[shown]] for shown in data["emt"]]
    return data, snapshot


def receipt_dir(ctx):
    return ctx.store.path.parent / "translation-dispatch" / ctx.harness["id"]


def shared_text(ctx, text):
    """Resolve quoted channel vocabulary before publishing a question or note to the shared board."""
    missing = set(translation_terms.MARKER.findall(text))
    if not missing:
        return text
    try:
        current = translation_terms.presentation_terms(ctx).canonical
    except ToolError:
        current = {}  # A previously issued spelling can still be resolved from its receipt.
    resolved = {token: current[token] for token in missing if token in current}
    missing.difference_update(resolved)
    # A channel can still quote its own packet after its vocabulary is detached or edited.
    if not missing:
        return translation_terms.restore_text(text, resolved)
    for path in receipt_dir(ctx).glob("*.json"):
        receipt = files.read_json(path)
        values = translation_terms.receipt_vocabulary(receipt)
        for token in missing.intersection(values):
            resolved[token] = values[token]
        missing.difference_update(resolved)
        if not missing:
            break
    return translation_terms.restore_text(text, resolved)


def dispatch(ctx, args):
    with locked(ctx.store.path):
        data, snapshot = dispatch_snapshot(ctx, args.block)
        name = uuid4().hex + ".json"
        files.write_json(receipt_dir(ctx) / name, snapshot)
    (ctx.dir / "translation").mkdir(exist_ok=True)
    return {"reply_file": f"translation/{name}", "packet": packet_text(data)}


def block_cmd(ctx, args):
    loop = loop_of(ctx)
    _seen_block(ctx, loop, args.block)
    rows = ctx.store.rows(args.block)
    own = records.current_texts(ctx.store, track(ctx.harness["id"]), [r["id"] for r in rows])
    result = {"block": ctx.store.block(args.block),
              "rows": _rows_view(rows, ctx.store.speakers(), own, decided_texts(ctx.store, [r["id"] for r in rows]))}
    terms = translation_terms.presentation_terms(ctx)
    if terms.source:
        result = display_context(terms, result)
        result["rows"] = present_rows(terms, result["rows"], {})
    return result


def translation_lines(rows, *, for_packet=False):
    for r in rows:
        yield common.format_row(r)
        if for_packet:
            if not r.get("translatable", True):
                yield "    [仅作上下文]"
            if r.get("continuation_of"):
                yield f"    [续接 {r['continuation_of']}]"
        if "confirmed_target" in r and r["confirmed_target"] == r.get("own_translation"):
            yield f"    [定稿同本通道] {r['confirmed_target']}"
            continue
        if "confirmed_target" in r:
            yield f"    [定稿] {r['confirmed_target']}"
        if "own_translation" in r:
            yield f"    [本通道] {r['own_translation']}"


def block_text(data):
    return "\n".join([f"# {data['block']['id']}", *translation_lines(data["rows"])])


def briefing_text(items):
    sections = []
    for item in items:
        body = item["body"].strip()
        first, _, rest = body.partition("\n")
        if first.strip() == f"# {item['title']}":
            body = rest.lstrip("\n")
        heading = f"## {item['title']}"
        if item["via"] != "*":
            heading += "（" + "、".join(item["via"]) + "）"
        sections.append(f"{heading}\n\n{body}".rstrip())
    return "\n\n".join(sections) or "（无适用指导）"


def packet_text(data):
    """Render the source and preceding blocks with the same rows as the block command."""
    sections = []
    for key, value in data.items():
        if value == [] or key == "task" and not (value.get("label") or value.get("risks")):
            continue
        if key == "binding_policy":
            if value == "ignore":
                sections.append("本块允许偏离定文。")
            continue
        if key == "tags":
            sections.append("标签：" + "、".join(f"{t['label']}({t['tag']})" for t in value))
            continue
        lines = ["# 【emt】用语对照（原文 → 译文）" if key == "emt" else f"# {key}"]
        if key == "block" and isinstance(value, dict):
            lines.extend(str(value[k]) for k in ("id", "title", "route") if value.get(k))
        elif key == "target_language":
            lines.append(value)
        elif key == "task":
            lines.extend(v if isinstance(v, str) else "、".join(map(str, v))
                         for k in ("label", "risks") if (v := value.get(k)))
        elif key == "synopsis":
            lines.extend(f"{item['block']} | {item['summary']}" for item in value)
        elif key == "briefing":
            lines.append(briefing_text(value))
        elif key == "source":
            lines.extend(translation_lines(value, for_packet=True))
        elif key == "glossary":
            lines.extend(glossary_lines(value))
        elif key == "emt":
            lines.extend(f"{source} → {target}" for source, target in value.items())
        elif key == "board":
            for item in value:
                lines.append(" | ".join([*item["rows"], item["title"], item["resolution"]]))
        elif key == "rules":
            for rule in value:
                lines.extend(rule_lines(rule))
        elif key == "near":
            for prior in value:
                tail = f"（仅末 {len(prior['rows'])} 行，全文用 block {prior['block']}）" if prior.get("partial") else ""
                lines.append(f"## {prior['block']}{tail}")
                lines.extend(translation_lines(prior["rows"], for_packet=True))
        else:
            lines.append(common.plain(value))
        sections.append("\n".join(lines))
    if "source" in data and "target_language" in data:
        bid = data["block"]["id"]
        sections.append(f"需要核对作品设定时，运行：python ./translate.py world --at {bid}\n"
                        f"需要更早的前文梗概时，运行：python ./translate.py synopsis --at {bid} [块…]")
        sections.append('按原文行 ID 返回每个可译行的译文：{"rows":[{"id":"…","target":"…"}]}')
    return "\n\n".join(sections)


def glossary_lines(terms):
    for term in terms:
        parts = [term["source"], term["target"]]
        for key, label in (("aliases", "可用"), ("avoid", "避免")):
            if term.get(key):
                parts.append(label + "：" + "、".join(term[key]))
        if term.get("literal"):
            parts.append(f"直译：{term['literal']}")
        if term.get("note"):
            parts.append(str(term["note"]))
        yield " | ".join(parts)


@context_view
def brief(ctx, args):
    loop = loop_of(ctx)
    block = args.block or loop.progress(ctx.harness["id"])["current"]
    if block is None:
        raise ToolError("全部块已通过；用 brief <块> 指定")
    _seen_block(ctx, loop, block)
    knowing = loop.knowing(ctx.harness["id"], block)
    return {"block": block, "tags": guides.focus(ctx.store, block),
            "briefing": guides.brief(ctx.store, ctx.stage.name, ctx.stage.role, block, knowing, include_origins=False)}


def brief_args(parser):
    parser.add_argument("block", nargs="?", help="缺省为当前块")


def search(ctx, args):
    loop = loop_of(ctx)
    _seen_block(ctx, loop, args.at, "检索")
    scope = loop.horizon(ctx.harness["id"], args.at)
    terms = translation_terms.presentation_terms(ctx)
    if not terms.source:
        return common.search(ctx, args, scope=scope)
    speakers = ctx.store.speakers()
    hits = []
    offset = common.page_offset(args)
    for block in scope:
        for row in ctx.store.rows(block):
            shown = terms.row(display_context(terms, row))
            if args.text in shown["text"]:
                if offset:
                    offset -= 1
                    continue
                hits.append({**shown, "block": block, "speaker_name": terms.display(common.speaker_name(speakers, row))})
                if len(hits) > args.limit:
                    return common.search_page(ctx, args, hits, speakers=speakers)
    return common.search_page(ctx, args, hits, speakers=speakers)


def search_args(parser):
    parser.add_argument("text")
    parser.add_argument("--at", required=True, metavar="块", help="必须是已开放的块；只在其视野内查找")
    common.page_args(parser)


def knowledge_cmd(prefix):
    def run(ctx, args):
        loop = loop_of(ctx)
        at = args.at or loop.progress(ctx.harness["id"])["current"]
        if not at:
            blocks = loop.blocks
            if not blocks:
                raise ToolError("翻译计划中暂无块")
            at = blocks[-1]
        _seen_block(ctx, loop, at)
        seen = loop.knowing(ctx.harness["id"], at)
        if prefix == "meta":
            return {"documents": [{"doc": k, "body": v} for k, v in docs.meta(ctx.store).items()]}
        if prefix == "guides":
            tags = guides.block_tags(ctx.store, at)
            found = guides.visible_guides(ctx.store, seen, lambda g: guides.applies(g, "translate", None, tags),
                                          include_origins=False)
            return {"at": at, "guides": [g for g in found if (g["body"] or "").strip()]}
        view = knowledge_view.View(ctx.store, seen, include_origins=False)
        if prefix == "term":
            return {"terms": list(view.terms().values())}
        return {"at": at, prefix: [{"name": n, **d} for n, d in view.entries(prefix).items()]}
    return context_view(run)


def at_args(parser):
    parser.add_argument("--at", metavar="块", help="以该块的视野过滤，缺省为当前块")


# ---- board -------------------------------------------------------------------

@context_view
def board(ctx, args):
    loop = loop_of(ctx)
    seen = loop.seen(ctx.harness["id"])
    items = visible_board(loop, seen)
    if args.id is None:
        return {"items": [{"id": i["id"], "anchor": i["anchor"], "kind": i["kind"], "title": i["title"],
                           "status": i["status"], "blocking": i["blocking"], "rev": i["rev"],
                           "my_stance": loop.stance(i, ctx.harness["id"])} for i in items]}
    item = next((i for i in items if i["id"] == args.id), None)
    if item is None:
        raise ToolError(f"条目 {args.id} 不存在或不在本通道视野内")
    return {**item, "thread": records.board_messages(ctx.store, item["id"]), "my_stance": loop.stance(item, ctx.harness["id"])}


def board_args(parser):
    parser.add_argument("id", nargs="?", type=int)


def board_text(data):
    if "items" in data:
        return "\n".join(f"{i['id']} [{i['status']}{'，阻塞' if i['blocking'] else ''}] {i['anchor']} {i['title']}"
                         f"（我的表态 {i['my_stance'] or '无'}）" for i in data["items"]) or "（审核区为空）"
    lines = [f"{data['id']} [{data['status']}] {data['anchor']} {data['title']}"]
    if data["data"].get("rows"):
        lines.append("相关行：" + "、".join(data["data"]["rows"]))
    lines.append(data["body"])
    if data["resolution"]:
        lines.append(f"结论：{data['resolution']}")
    lines += [f"- {m['author']} {m['kind']}：{m['text']}" for m in data["thread"]]
    return "\n".join(lines)


def ask(ctx, args):
    loop = loop_of(ctx)
    _seen_block(ctx, loop, args.block, "提问")
    rows = args.row or []
    located = ctx.store.row_blocks(rows)
    seen = set(loop.horizon(ctx.harness["id"], args.block))
    bad = [r for r in rows if located.get(r) not in seen]
    if bad:
        raise ToolError(f"这些消息不在 {args.block} 的视野内: {' '.join(bad)}")
    iid = records.board_add(ctx.store, ctx.stage.name, f"block:{args.block}", "question",
                            shared_text(ctx, args.title), shared_text(ctx, args.body),
                            ctx.harness["id"], args.blocking, {"rows": rows}, actor=ctx.actor)
    return {"id": iid}


def ask_args(parser):
    parser.add_argument("--block", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--body", required=True)
    parser.add_argument("--row", action="append", help="相关消息 id，可重复")
    parser.add_argument("--blocking", action="store_true", help="卡住整块：先跳过本块继续后面的块")


def _item_for(ctx, iid):
    loop = loop_of(ctx)
    item = next((i for i in visible_board(loop, loop.seen(ctx.harness["id"])) if i["id"] == iid), None)
    if item is None:
        raise ToolError(f"条目 {iid} 不存在或不在本通道视野内")
    return item


def reply(ctx, args):
    item = _item_for(ctx, args.id)
    records.board_message(ctx.store, item["id"], ctx.harness["id"], "reply", shared_text(ctx, args.text), actor=ctx.actor)
    return {"id": item["id"], "replied": True}


def reply_args(parser):
    parser.add_argument("id", type=int)
    parser.add_argument("text")


def ack(ctx, args):
    item = _item_for(ctx, args.id)
    if item["status"] != "resolved":
        raise ToolError("只能对已有用户结论（resolved）的条目表态")
    if args.stance == "object" and not (args.note or "").strip():
        raise ToolError("object 必须写理由（--note）")
    records.board_message(ctx.store, item["id"], ctx.harness["id"], args.stance, shared_text(ctx, args.note or ""), actor=ctx.actor)
    return {"id": item["id"], "stance": args.stance, "rev": item["rev"]}


def ack_args(parser):
    parser.add_argument("id", type=int)
    parser.add_argument("stance", choices=("agree", "applied", "object"))
    parser.add_argument("--note", default="")


# ---- submit ------------------------------------------------------------------

def submit(ctx, args):
    data = common.read_submission(ctx, args.file)
    path = common.submission_path(ctx, args.file)
    with locked(ctx.store.path):
        snapshot = None
        if path.parent == ctx.dir / "translation":
            snapshot = files.read_json(receipt_dir(ctx) / path.name)
        if snapshot is None:
            raise ToolError("没有找到这次派发记录，请提交 packet 或 dispatch 指定的译稿文件")
        return submit_dispatched(ctx, data, snapshot)


def redispatch_result(block):
    return {"accepted": False, "block": block, "redispatch": block, "problems": ["本次派发的输入已变化"]}, 2


def submit_dispatched(ctx, data, snapshot):
    block = snapshot["block"]
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list) or set(data) - {"rows", "block"}:
        raise ToolError('译者回复需要 {"rows":[{"id":"…","target":"…"}]}')
    if data.get("block", block) != block:
        raise ToolError("回复的块与派发任务不符")
    rows = data["rows"]
    if any(not isinstance(r, dict) or not isinstance(r.get("id"), str) or set(r) - {"id", "target", "note"} for r in rows):
        raise ToolError("译文行需要 id、target，可选 note")
    _, current = dispatch_snapshot(ctx, block, present=False)
    if (current["withdrawal"] != snapshot["withdrawal"] or current["material"] != snapshot["material"]
            or current["rows"] != snapshot["rows"]):
        return redispatch_result(block)
    rows, positions = translation_terms.restore(rows, snapshot)
    if any(current["drafts"].get(r["id"]) not in (snapshot["drafts"].get(r["id"]), r.get("target")) for r in rows):
        return redispatch_result(block)
    signed = [{**r, **current["rows"].get(r["id"], {})} for r in rows]
    return _store_rows(ctx, block, signed, positions, snapshot)


def _store_rows(ctx, block, rows, positions, receipt):
    loop, hid = loop_of(ctx), ctx.harness["id"]
    loop.require_admission()
    if block not in loop.blocks or block not in loop.progress(hid)["opened"]:
        raise ToolError(f"块 {block} 还没有向本通道开放")
    if block in loop.confirmed() or loop.accepts(hid, block) != "translate":
        raise ToolError(f"块 {block} 本通道不翻译")
    problems, signals = loop.check(block, rows)
    if problems or signals:
        terms = translation_terms.Glossary.from_receipt(receipt)
    if problems:
        return {"accepted": False, "block": block, "problems": display_context(terms, problems, "problems")}, 1
    changed = records.put_texts(ctx.store, track(hid), ctx.stage.name, hid, [
        {"row": r["id"], "body": r["target"], "note": r.get("note"), "term_positions": positions.get(r["id"], []),
         **{k: r[k] for k in ("source_signature", "input_signature") if k in r}}
        for r in rows], actor=ctx.actor)
    anchors = [f"row:{r['id']}" for r in loop.rows(block)]
    signed = {r["id"]: r.get("source_signature") for r in rows}
    records.put_marks(ctx.store, ctx.stage.name, hid, [
        {"anchor": f"row:{s['row']}", "level": "yellow", "reason": s["reason"],
         "refs": {"source_signature": signed[s["row"]]}}
        for s in signals], "check", anchors, actor=ctx.actor)
    return {"accepted": True, "block": block, "changed": len(changed),
            "signals": display_context(terms, signals) if signals else []}


def submit_args(parser):
    parser.add_argument("file", help="本次派发的 reply_file，内容为译者返回的 JSON")


def submit_text(data):
    if "redispatch" in data:
        return f"本块材料已更新，请重新读取 packet {data['block']} 后核对译稿。"
    if not data["accepted"]:
        return f"未入库 {data['block']}：\n" + common.problems_text(data["problems"])
    lines = [f"已入库 {data['block']}：{data['changed']} 行有变化"]
    lines += common.signal_lines(data["signals"])
    return "\n".join(lines)


def worker_packet(ctx, args):
    task = dispatch(ctx, args)
    return f"{task['packet']}\n\n交稿命令：python ./translate.py submit {task['reply_file']}"


def worker_status(ctx, args):
    loop, hid = loop_of(ctx), ctx.harness["id"]
    if loop.admission_problems():
        return "翻译准入待处理，请在翻译清单查看原文前置视野问题。"
    progress = loop.progress(hid)
    block = progress["current"]
    lines = []
    if block is not None:
        lines.append(f"当前块：{block}\npython ./translate.py packet {block}")
    elif any(t["state"] == "blocked" for t in progress["tasks"]):
        lines.append("暂无可译块，等待阻塞问题处理。")
    assigned = {t["block"] for t in progress["tasks"] if t["state"] not in ("skipped", "context", "confirmed")}
    items = visible_board(loop, assigned.intersection(progress["opened"]))
    pending = sum(i["status"] == "open" for i in items)
    stances = {i["id"]: loop.stance(i, hid) for i in items if i["status"] == "resolved"}
    review = [iid for iid, stance in stances.items() if stance is None]
    if review:
        lines.append(f"有 {len(review)} 条用户结论待核对：python ./translate.py board {review[0]}")
    if "object" in stances.values():
        lines.append("有异议待跟进：python ./translate.py board")
    if pending:
        lines.append(f"有 {pending} 条未决问题，可查看讨论：python ./translate.py board")
    return "\n".join(lines) or "本通道本轮翻译已完成。"


def worker_synopsis(ctx, args):
    """Specific earlier summaries, or pages starting at the recent end of the permitted horizon."""
    block = translation_block(ctx, args.at)
    loop, hid = loop_of(ctx), ctx.harness["id"]
    earlier = loop.horizon(hid, block)[:-1]
    allowed = set(earlier)
    if outside := [b for b in args.blocks if b not in allowed]:
        raise ToolError(f"这些块不在 {block} 的前文视野内：{' '.join(outside)}")
    if args.blocks:
        if args.all or args.page != 1 or args.limit != common.PAGE_SIZE:
            raise ToolError("已指定块号，请省略 --all、--page 和 --limit")
        selected, hint = list(dict.fromkeys(args.blocks)), ""
    else:
        selected, hint = common.page(earlier[::-1], args)
        selected.reverse()  # within a page read in story order
    view = knowledge_view.View(ctx.store, loop.knowing(hid, block), include_origins=False)
    terms = translation_terms.presentation_terms(ctx)
    lines = [f"{b} | {terms.display((view.synopsis(b) or {}).get('summary') or '（项目梗概缺失）')}"
             for b in selected]
    if hint:
        lines.append(hint)
    return "\n".join(lines) or "（本块没有更早的前文）"


def synopsis_args(parser):
    parser.add_argument("blocks", nargs="*", metavar="块", help="只看这些块，省略时从最近的可见前文向前分页")
    at_args(parser)
    common.page_args(parser, allow_all=True)


def worker_world(ctx, args):
    block = translation_block(ctx, args.at)
    knowing = loop_of(ctx).knowing(ctx.harness["id"], block)
    view = knowledge_view.View(ctx.store, knowing, include_origins=False)
    terms = translation_terms.presentation_terms(ctx)
    return "\n\n".join(f"## {terms.display(d['title'])}\n{terms.display(d['body'])}" for d in view.entries("world").values()) or "（本块没有可查阅的设定）"


DISCUSSION_COMMANDS = {
    "board": Command("查看视野内的问题、讨论和用户结论", board, board_args, board_text),
    "ask": Command("向用户提交带原文依据的问题", ask, ask_args, lambda d: f"已提问 #{d['id']}"),
    "reply": Command("在已有问题下回复或补充证据", reply, reply_args, lambda d: f"已回复 #{d['id']}"),
    "ack": Command("对用户结论表态：agree / applied / object", ack, ack_args, lambda d: f"已表态 #{d['id']}：{d['stance']}"),
}


STAGE = Stage(
    number=5, name="translate", command="translate", title="翻译",
    commands={"status": Command("当前块与下一步", worker_status),
              "packet": Command("领取本块翻译材料和交稿文件名", worker_packet, brief_args),
              "world": Command("按需查阅本块可见的设定", worker_world, at_args),
              "synopsis": Command("按需查阅视野内更早前文的项目梗概", worker_synopsis, synopsis_args),
              "search": Command("在指定块的剧情视野内检索原文", search, search_args, common.search_text),
              "block": Command("读取已开放视野内一块的原文", block_cmd, common.block_args, block_text),
              **DISCUSSION_COMMANDS,
              "submit": Command("提交本次领取的译稿", submit, submit_args, submit_text)},
)


# Outside the worker directory, the controller operates a registered channel through the admin CLI.
CHANNEL_COMMANDS = {
    "status": Command("各块进度：passed / pending / stale / blocked / skipped / context / confirmed", status, text=status_text),
    "dispatch": Command("领取任务：只向译者转发 packet，回复保存到 reply_file", dispatch, brief_args),
    "packet": Command("一块的完整翻译输入（标签、翻译指导、原文、近处、梗概、用语、规则、审核区）", run_packet,
                      packet_args, packet_text),
    "brief": Command("本块的标签与适用的翻译指导", brief, brief_args,
                     guides.brief_text),
    "block": Command("读取视野内一块的原文（附定稿与本通道译文）", block_cmd, common.block_args, block_text),
    "context": Command("近处消息与前文梗概（同 packet 的 near、synopsis 两节）",
                       context, packet_args, packet_text),
    "search": Command("在已开放块的视野内查找原文", search, search_args, common.search_text),
    "meta": Command("用户维护的基础资料", knowledge_cmd("meta"), at_args),
    "glossary": Command("查阅用语集", knowledge_cmd("term"), at_args,
                        lambda data: "\n".join(glossary_lines(data["terms"]))),
    "world": Command("视野内可见的共享 world", knowledge_cmd("world"), at_args),
    "rules": Command("视野内可见的共享规则", knowledge_cmd("rule"), at_args),
    "guides": Command("当前块按标签和剧情视野可查阅的翻译指导", knowledge_cmd("guides"), at_args),
    **DISCUSSION_COMMANDS,
    "submit": Command("校验并提交一块译文", submit, submit_args, submit_text)}
