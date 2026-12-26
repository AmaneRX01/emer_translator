"""Stage 4 unification: the coordinator merges harness work into shared knowledge.

The coordinator is itself a harness: it queries every reading / rules harness's submissions (no
snapshots), writes shared entries and the rulings that account for each harness item, and asks the
user to rule on conflicts. The user answers questions and updates shared knowledge through ``python cli/emt.py``.
"""
from __future__ import annotations

from emt.documents import catalog as docs, guides
from emt.database import worklist
from emt.database.project_lock import locked
from emt.knowledge import service as knowledge
from emt.consistency.inputs import knowledge_rows
from emt.validation.reading import SUMMARY_MAX_CHARS
from emt.validation.common import check_fields, text_ok
from emt.errors import ToolError
from emt.paths import NAME
from emt.stages import Command, Stage, common, guide_routing, binding_review
from emt.validation import knowledge as knowledge_validation

QUESTION_KINDS = ("world", "consistency", "style", "glossary", "synopsis")
GATHER_KINDS = ("world", "consistency", "style", "reading")
SHARED_KINDS = ("term", "world", "rule", "guide", "synopsis")
LOOKUP_KINDS = (*SHARED_KINDS, "meta", "ruling", "question")


def harnesses(ctx):
    if not hasattr(ctx, "_harnesses"):
        ctx._harnesses = knowledge.Harnesses(ctx.store)
    return ctx._harnesses


# ---- gather ------------------------------------------------------------------

def referenced_rows(store, block):
    """A block filter means direct evidence or explicit scope, not the whole visible history."""
    if block is None:
        return set()
    if store.block(block) is None:
        raise ToolError(f"没有剧情块 {block}")
    return {r[0] for r in store.conn.execute("SELECT id FROM row WHERE active AND block=?", (block,))}


def references(data, block, rows):
    if not isinstance(data, dict):
        return False
    scope = data.get("applies_to") or {}
    return (block in scope.get("blocks", ()) or bool(rows.intersection(scope.get("rows", ())))
            or bool(rows.intersection(knowledge_rows(data)))
            or any(rows.intersection(option.get("refs", ())) for option in data.get("options", ()))
            or f"synopsis:{block}" in data.get("products", ()))


def lookup_args(parser):
    parser.add_argument("--key", help="精确的完整键")
    parser.add_argument("--block", help="只看本块梗概、明确指定本块或引用本块原文的条目")
    common.page_args(parser, allow_all=True)


def gather(ctx, args):
    rows = referenced_rows(ctx.store, args.block)
    hid = args.harness or (args.key.partition(":")[0] if args.key else None)
    matches = []
    for h in harnesses(ctx).items(args.kind, hid):
        # Page items across harnesses. Include the originating submission on every page
        # it spans, and keep even empty submissions reachable for reopen.
        submissions = {s["key"]: s for s in h["submissions"]}
        for i in h["items"]:
            if args.key is not None and i["key"] != args.key:
                continue
            if args.block is not None:
                if args.kind == "reading":
                    if i["block"] != args.block:
                        continue
                elif not references(i["data"], args.block, rows):
                    continue
            matches.append((h, submissions[i.get("block") or i["topic"]], i))
        if args.key is None and args.block is None:
            matches.extend((h, s, None) for s in h["submissions"] if "empty" in s)
            if not submissions:
                matches.append((h, None, None))
    if args.kind == "reading" and args.block is None:
        order = {bid: i for i, (bid,) in enumerate(ctx.store.conn.execute("SELECT id FROM block WHERE active ORDER BY ord"))}
        matches.sort(key=lambda m: order.get(m[2]["block"], len(order)) if m[2] else len(order))
    selected, hint = common.page(matches, args)
    grouped = {}
    for h, submission, item in selected:
        group = grouped.setdefault(h["harness"], {**h, "submissions": [], "items": []})
        if submission and (not group["submissions"] or group["submissions"][-1] != submission):
            group["submissions"].append(submission)
        if item:
            group["items"].append({**item, "record": submission["id"]})
    return {"kind": args.kind, "harnesses": list(grouped.values()), "next": hint}


def gather_args(parser):
    parser.add_argument("kind", choices=GATHER_KINDS)
    parser.add_argument("--harness", help="只看一个 harness")
    lookup_args(parser)


def gather_text(data):
    lines = []
    for h in data["harnesses"]:
        lines.append(f"## {h['harness']}：{'纳入' if h['included'] else '未纳入'}")
        lines += [f"问题：{p}" for p in h["problems"][:20]]
        for i in h["items"]:
            key = f"{i['key']} #{i['record']}"
            d = i["data"]
            if data["kind"] == "reading":
                lines.append(f"{key} | {d['summary']}（{' '.join(d['refs'])}）")
                if d.get("findings"):
                    lines.append(common.indented(common.plain(d["findings"])))
                continue
            label = " ".join(str(i[k]) for k in ("type", "kind", "topic") if i.get(k))
            if i.get("subject"):
                label += f" | 对象 {i['subject']}"
            if i.get("title"):
                label += f" | {i['title']}"
            lines.append(f"### {key} [{label}]")
            lines.append(common.plain({k: v for k, v in d.items() if k != "id"}))
        for s in h["submissions"]:
            if "empty" in s:
                lines += [f"提交 #{s['id']} {s['kind']}/{s['key']}（无条目）", common.plain(s["empty"])]
    if data["next"]:
        lines.append(data["next"])
    return "\n".join(lines) or "（没有可汇集的 harness）"


# ---- shared entries ----------------------------------------------------------

def put(ctx, args):
    body = common.read_submission(ctx, args.file)
    if not isinstance(body, dict) or not isinstance(body.get("key"), str) or "data" not in body:
        raise ToolError('文件必须是 {"key": "<种类>:<名称>", "data": {...}}')
    key = body["key"]
    if key.split(":", 1)[0] not in ("term", "world", "rule", "guide", "synopsis"):
        raise ToolError("只能写 term、world、rule、guide、synopsis；meta 由用户维护")
    if key.startswith("guide:"):
        return put_guide(ctx, key[len("guide:"):], body["data"])
    with locked(ctx.store.path):
        problems = knowledge_validation.validate_entry(ctx, key, body["data"])
        if problems:
            return {"accepted": False, "key": key, "problems": problems}, 1
        ctx.store.put_knowledge(key, None, body["data"], actor=ctx.actor)
    return {"accepted": True, "key": key, "recorded": True}


GUIDE_DATA = {"body", "stages", "tags", "reveal_after", "title", "editions"}


def put_guide(ctx, file, data):
    """A guidance body under guides/ and, when ``stages`` is given, its routing in guides.yaml."""
    data = {"body": data} if isinstance(data, str) else data
    if not isinstance(data, dict) or set(data) - GUIDE_DATA or not isinstance(data.get("body", ""), str):
        raise ToolError(f"guide 的 data 是 markdown 正文，或只含 {'、'.join(sorted(GUIDE_DATA))} 的对象")
    if "stages" not in data and set(data) - {"body"}:
        raise ToolError("改适配须同时写明 stages；只改正文时只给 body")
    routing = {k: v for k, v in data.items() if k != "body"} if "stages" in data else None
    with ctx.store.tx(ctx.actor, "guide.put", file):
        guides.put_guide(ctx.store, file, routing, data.get("body"), coordinator=True)
        worklist.finish(ctx.store, "", "guide", file)
    return {"accepted": True, "key": f"guide:{file}", "file": f"guides/{file}.md"}


def accepted_text(data):
    if not data["accepted"]:
        head = f"未入库 {data['key']}" if data.get("key") else "未入库"
        return head + "：\n" + common.problems_text(data["problems"])
    return f"已写入 {data['key']}" + (f"（{data['file']}）" if data.get("file") else "")


def tags(ctx, args):
    return {"tags": guides.tagdefs(ctx.store)}


def tags_text(data):
    return "\n".join(f"{t} {d.get('label') or ''} [{d.get('kind', 'content')}]"
                     + (f" 说话人 {' '.join(d['speakers'])}" if d.get("speakers") else "")
                     for t, d in data["tags"].items()) or "（没有定义标签）"


def file_args(parser):
    parser.add_argument("file", help="本工作目录内的 JSON 文件")


def drop(ctx, args):
    prefix = args.key.split(":", 1)[0]
    if prefix not in ("term", "world", "rule", "guide", "synopsis", "ruling", "question"):
        raise ToolError("只能删除 term、world、rule、guide、synopsis、ruling、question")
    with locked(ctx.store.path):
        if prefix == "guide":
            removed = guides.remove_guide(ctx.store, args.key[len("guide:"):])
            guides.settle(ctx.store, args.key[len("guide:"):], ctx.actor)
            return {"key": args.key, "removed": removed}
        item = ctx.store.knowledge_item(args.key)
        if item is None:
            raise ToolError(f"没有 {args.key}")
        if prefix == "ruling" and item["by"] == "user":
            raise ToolError("用户的裁定不能由统筹删除")
        ctx.store.put_knowledge(args.key, None, item["data"], deleted=True, actor=ctx.actor, expected_rev=item["rev"])
    return {"key": args.key, "removed": True}


def reopen(ctx, args):
    if not text_ok(args.reason):
        raise ToolError("请填写退回原因")
    return worklist.reopen_artifact(ctx.store, args.record, args.reason, ctx.actor)


def reopen_args(parser):
    parser.add_argument("record", type=int, help="gather 列出的提交记录 ID")
    parser.add_argument("--reason", required=True)


def reopen_shared(ctx, args):
    kind, _, name = args.key.partition(":")
    if not name or kind not in ("term", "world", "rule", "guide", "synopsis", "ruling", "question"):
        raise ToolError("请选择阶段四的共享条目或统筹记录")
    if not text_ok(args.reason):
        raise ToolError("请填写退回原因")
    if kind == "guide":
        with ctx.store.tx(ctx.actor, "work.reopen", args.key, {"reason": args.reason}):
            if name not in {g["file"] for g in guides.guides(ctx.store)}:
                raise ToolError(f"没有可退回的 {args.key}")
            worklist.queue(ctx.store, "", kind, name, args.reason)
    else:
        with locked(ctx.store.path):
            item = ctx.store.knowledge_item(args.key)
            if item is None:
                raise ToolError(f"没有可退回的 {args.key}")
            if (kind == "ruling" and item["by"] == "user") or (kind == "question" and answers(ctx.store, name)):
                raise ToolError("统筹不能退回用户裁定或已裁定的问题")
            ctx.store.put_knowledge(args.key, None, item["data"], deleted=True, actor=ctx.actor,
                                    expected_rev=item["rev"], rework_reason=args.reason)
    return {"key": args.key, "pending": True}


def reopen_shared_args(parser):
    key_args(parser)
    parser.add_argument("--reason", required=True)


def key_args(parser):
    parser.add_argument("key", help="如 rule:pw-1、world:people、ruling:r1")


def shared(ctx, args):
    prefix = args.prefix
    if args.key is not None:
        kind, _, name = args.key.partition(":")
        if kind not in LOOKUP_KINDS or not name or prefix and kind != prefix:
            raise ToolError("--key 需要与种类相符的完整键，如 rule:pw-1")
        prefix = kind
    rows = referenced_rows(ctx.store, args.block)
    items = []
    for p in (prefix,) if prefix else SHARED_KINDS:
        if p == "guide":
            items += [{"key": f"guide:{g['file']}", "by": "user", "data": g} for g in guides.guides(ctx.store)]
        elif p == "meta":
            items += [{"key": f"meta:{n}", "by": "user", "data": t} for n, t in docs.meta(ctx.store).items()]
        else:
            found = [ctx.store.knowledge_item(args.key)] if args.key else ctx.store.knowledge_items(p + ":")
            items += [{"key": i["key"], "by": i["by"], "data": i["data"]}
                      for i in found if i]
    if args.key:
        items = [i for i in items if i["key"] == args.key]
    if args.block:
        items = [i for i in items if (i["key"] == f"synopsis:{args.block}" if i["key"].startswith("synopsis:")
                                     else references(i["data"], args.block, rows))]
    items, hint = common.page(items, args)
    return {"items": items, "index": not (prefix or args.all or args.block), "next": hint}


def shared_args(parser):
    parser.add_argument("prefix", nargs="?", choices=LOOKUP_KINDS, help="省略时列索引，用 --key 取单条全文")
    lookup_args(parser)


def shared_text(data):
    if data["index"]:
        lines = ["共享键（--key 查看全文）"] if data["items"] else []
        for i in data["items"]:
            d = i["data"]
            title = d.get("title") or d.get("target") or d.get("type")
            lines.append(i["key"] + (f" | {title}" if isinstance(title, str) else ""))
    else:
        lines = [f"## {i['key']}（{i['by']}）\n{common.plain(i['data'])}" for i in data["items"]]
    if data["next"]:
        lines.append(data["next"])
    return "\n".join(lines) or "（无）"


# ---- rulings and questions ---------------------------------------------------

def _sources_problems(ctx, values, label):
    keys = harnesses(ctx).keys()
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        return [f"{label} 必须是来源键数组"]
    return [f"{label}: 来源 {v} 不存在" for v in values if v not in keys]


def ruling(ctx, args):
    data = common.read_submission(ctx, args.file)
    problems = []
    if not check_fields(problems, data, ("id", "product", "category", "sources", "reason"), ("candidates",)):
        return {"accepted": False, "problems": problems}, 1
    rid = data["id"]
    if not isinstance(rid, str) or not NAME.fullmatch(rid):
        problems.append("id 只能包含字母、数字、点、横线和下划线")
    if data["category"] not in knowledge.AGENT_CATEGORIES:
        problems.append(f"统筹只能登记 {', '.join(knowledge.AGENT_CATEGORIES)}；分歧须用 ask 交用户裁定")
    with locked(ctx.store.path):
        product = data["product"]
        if product is not None and (not isinstance(product, str) or not knowledge.shared(ctx.store, product)):
            problems.append("product 必须是现有共享条目的键（如 rule:pw-1、guide:voice/emma）或 null")
        if data["category"] == "dropped" and product is not None:
            problems.append("dropped 的 product 应为 null")
        if not text_ok(data["reason"]):
            problems.append("reason 必须写明依据（如回查了哪些原文）")
        problems += _sources_problems(ctx, data["sources"], "sources")
        candidates = data.get("candidates", [])
        if not isinstance(candidates, list):
            problems.append("candidates 必须是数组")
        else:
            for i, c in enumerate(candidates):
                if not isinstance(c, dict) or not isinstance(c.get("source"), str):
                    problems.append(f"candidates[{i}] 必须带 source")
                else:
                    problems += _sources_problems(ctx, [c["source"]], f"candidates[{i}]")
        existing = ctx.store.knowledge_item(f"ruling:{rid}") if isinstance(rid, str) else None
        if existing and existing["by"] == "user":
            problems.append(f"ruling:{rid} 是用户的裁定，统筹不能覆盖")
        if problems:
            return {"accepted": False, "problems": problems}, 1
        record = {k: v for k, v in data.items() if k != "id"}
        ctx.store.put_knowledge(f"ruling:{rid}", None, record, actor=ctx.actor,
                                expected_rev=existing["rev"] if existing else None)
    return {"accepted": True, "key": f"ruling:{rid}"}


def ask(ctx, args):
    data = common.read_submission(ctx, args.file)
    problems = []
    if not check_fields(problems, data, ("id", "kind", "title", "question", "products", "options"),
                 ("candidates", "recommendation", "related")):
        return {"accepted": False, "problems": problems}, 1
    qid = data["id"]
    if not isinstance(qid, str) or not NAME.fullmatch(qid):
        problems.append("id 只能包含字母、数字、点、横线和下划线")
    if data["kind"] not in QUESTION_KINDS:
        problems.append(f"kind 只能是 {', '.join(QUESTION_KINDS)}")
    for field in ("title", "question"):
        if not text_ok(data[field]):
            problems.append(f"{field} 必须是非空字符串")
    with locked(ctx.store.path):
        if not isinstance(data["products"], list) or any(
                not isinstance(p, str) or not knowledge.shared(ctx.store, p) for p in data["products"]):
            problems.append("products 必须是现有共享条目的键数组（没有共享条目时为 []）")
        options = data["options"]
        if not isinstance(options, list) or not options:
            problems.append("options 必须是非空数组")
            options = []
        ids = []
        for i, o in enumerate(options):
            label = f"options[{i}]"
            if not check_fields(problems, o, ("id", "label", "text"), ("sources", "refs"), f"{label} "):
                continue
            for field in ("id", "label", "text"):
                if not isinstance(o[field], str) or not o[field].strip():
                    problems.append(f"{label}.{field} 必须是非空字符串")
            if isinstance(o["id"], str):
                ids.append(o["id"])
            problems += _sources_problems(ctx, o.get("sources", []), f"{label}.sources")
            refs = o.get("refs", [])
            if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
                problems.append(f"{label}.refs 必须是消息 ID 数组")
            else:
                located = ctx.store.row_blocks(refs)
                problems += [f"{label}.refs: 消息 {r} 不存在" for r in refs if r not in located]
        if len(set(ids)) != len(ids):
            problems.append("选项 id 必须唯一")
        candidates = data.get("candidates", [])
        if not isinstance(candidates, list):
            problems.append("candidates 必须是数组")
        else:
            for i, c in enumerate(candidates):
                if not isinstance(c, dict) or not isinstance(c.get("source"), str):
                    problems.append(f"candidates[{i}] 必须带 source")
                else:
                    problems += _sources_problems(ctx, [c["source"]], f"candidates[{i}]")
        if isinstance(qid, str) and answers(ctx.store, qid):
            problems.append(f"问题 {qid} 已由用户裁定，不能再修改；新的分歧另提一个问题")
        if problems:
            return {"accepted": False, "problems": problems}, 1
        record = {k: v for k, v in data.items() if k != "id"}
        ctx.store.put_knowledge(f"question:{qid}", None, record, actor=ctx.actor)
    return {"accepted": True, "key": f"question:{qid}"}


def answers(store, qid):
    return {n: i for n, i in knowledge.live(store, "ruling").items() if i["data"].get("question") == qid}


def questions(store):
    """Each question with its state: pending, ruled (awaiting application) or applied."""
    applied = knowledge.live(store, "applied")
    rulings_by_q = {}
    for n, item in knowledge.live(store, "ruling").items():
        if q := item["data"].get("question"):
            rulings_by_q.setdefault(q, {})[n] = item
    result = []
    for qid, item in knowledge.live(store, "question").items():
        ruled = rulings_by_q.get(qid, {})
        mark = applied.get(qid)
        state = ("pending" if not ruled else
                 "applied" if mark and mark["data"].get("rulings") == knowledge.ruling_signatures(ruled) else "ruled")
        result.append({"id": qid, "state": state, **item["data"],
                       "rulings": [{"key": f"ruling:{n}", **r["data"]} for n, r in ruled.items()]})
    return result


def apply(ctx, args):
    with locked(ctx.store.path):
        ruled = answers(ctx.store, args.question)
        if not ruled:
            raise ToolError(f"问题 {args.question} 尚未由用户裁定")
        ctx.store.put_knowledge(f"applied:{args.question}", None,
                                      {"rulings": knowledge.ruling_signatures(ruled)}, actor=ctx.actor)
    return {"question": args.question, "applied": True, "recorded": True}


def question_args(parser):
    parser.add_argument("question", help="问题 id")


def questions_cmd(ctx, args):
    rows = referenced_rows(ctx.store, args.block)
    matches = [q for q in questions(ctx.store)
               if (args.question is None or q["id"] == args.question)
               and (args.state is None or q["state"] == args.state)
               and (args.block is None or references(q, args.block, rows))]
    selected, hint = common.page(matches, args)
    return {"questions": selected, "detail": args.question is not None or args.all, "next": hint}


def questions_args(parser):
    parser.add_argument("question", nargs="?", help="问题 ID，指定时显示问题、选项和裁定全文")
    parser.add_argument("--state", choices=("pending", "ruled", "applied"))
    common.block_filter_args(parser)
    common.page_args(parser, allow_all=True)


def questions_text(data):
    lines = []
    for q in data["questions"]:
        lines.append(f"## {q['id']} [{q['state']}] {q['title']}")
        if not data["detail"]:
            continue
        lines.append(common.plain({k: v for k, v in q.items() if k not in ("id", "state", "title", "rulings")}))
        for r in q["rulings"]:
            detail = {k: v for k, v in r.items() if k != "key"}
            lines += [f"裁定 {r['key']}：", common.indented(common.plain(detail))]
    if data["next"]:
        lines.append(data["next"])
    return "\n".join(lines) or "（没有待裁决问题）"


# ---- checks ------------------------------------------------------------------

def echoes(ctx, args):
    data = knowledge.echoes(ctx.store, harnesses(ctx), args.min_chars, args.max_rows, args.cross_block)
    groups, hint = common.page(data["groups"], args)
    return {**data, "groups": groups, "total": len(data["groups"]), "next": hint}


def echoes_args(parser):
    parser.add_argument("--min-chars", type=int, default=4, help="去掉空白与标点后的最短字数，缺省 4")
    parser.add_argument("--max-rows", type=int, default=50, help="超过该行数的组视为套话，只计数，缺省 50")
    parser.add_argument("--cross-block", action="store_true", help="只列出分布在两个及以上剧情块的组")
    common.page_args(parser, allow_all=True)


def echoes_text(data):
    lines = [f"{'、'.join(g['covered_by']) or '（未覆盖）'} | {len(g['rows'])} 行 {len(g['blocks'])} 块 | {g['text']}\n"
             f"    {' '.join(g['rows'])}" for g in data["groups"]]
    lines.append(f"共 {data['total']} 组，未覆盖 {data['uncovered']} 组；超过行数上限的套话 {data['filtered_common']} 组")
    if data["next"]:
        lines.append(data["next"])
    return "\n".join(lines)


def validate(ctx, args):
    problems = knowledge_validation.validate(ctx)
    return {"problems": problems, "passed": not problems}, 1 if problems else 0


def problems_text(data):
    return "\n".join(common.issue_lines(data["problems"])) or "通过"


def reconcile(ctx, args):
    result = knowledge.reconcile(ctx, harnesses(ctx))
    return {**result, "passed": not result["problems"]}, 1 if result["problems"] else 0


def reconcile_text(data):
    head = (f"已登记去向 {data['sources']['registered']}/{data['sources']['total']} 条；决定："
            + "，".join(f"{k} {v}" for k, v in data["rulings"].items()))
    return head + "\n" + ("\n".join(common.issue_lines(data["problems"])) or "对账通过")


def status(ctx, args):
    qs = questions(ctx.store)
    counts = {p: len(knowledge.live(ctx.store, p)) for p in ("term", "world", "rule", "synopsis", "ruling")}
    counts["guide"] = len(guides.guides(ctx.store))
    included = {h["harness"]: h["included"] for kind in ("world", "consistency")
                for h in harnesses(ctx).items(kind)}
    reconciled = knowledge.reconcile(ctx, harnesses(ctx))["problems"]
    current = knowledge.status(ctx.store)
    pending = [q["id"] for q in qs if q["state"] != "applied"]
    tasks = worklist.pending(ctx.store, "")
    private_tasks = {}
    for row in ctx.store.conn.execute("SELECT w.* FROM work_item w JOIN harness h ON w.owner=h.id "
                                      "WHERE h.status='active' ORDER BY w.owner,w.kind,w.key"):
        private_tasks.setdefault(row["owner"], []).append(dict(row))
    waiting = any(included.get(hid) for hid in private_tasks)
    review = binding_review.status(ctx.store)
    routing = guide_routing.status(ctx.store)
    return {"entries": counts, "harnesses": included, "questions_open": pending,
            "pending": tasks, "harness_pending": private_tasks,
            "reconcile_problems": len(reconciled), "knowledge": current,
            "binding_review": review, "guide_routing": routing,
            "consistent": current["consistent"] and not reconciled and not pending and not tasks and not waiting
                          and routing != "pending" and review != "pending"}


def status_text(data):
    return "\n".join([
        "共享条目："+"，".join(f"{p} {n}" for p,n in data["entries"].items()),
        f"对账问题 {data['reconcile_problems']}",
        {"pending": "指导分块待确认，请在本对话审阅 tag-plan 后应用", "applied": "指导分块已确认并应用",
         "empty": "暂无翻译指导"}[data["guide_routing"]],
        {"pending": "定文待审议，请运行 binding-plan", "applied": "定文方案已确认",
         "legacy": "旧项目沿用原定文流程", "started": "已登记翻译"}[data["binding_review"]],
        *worklist.list_text(data["pending"]),
        *(f"{hid} {line}" for hid, items in data["harness_pending"].items() for line in worklist.list_text(items)),
        "一致" if data["consistent"] else "不一致"])


STAGE = Stage(
    number=4,
    name="unification",
    command="unify",
    title="统一与共识",
    commands={**common.pick("brief", "meta", "blocks", "block", "search", "speakers", "chapters", "choices", "graph"),
              "gather": Command("汇集各 harness 的私有成果（实时查询，含纳入判定）", gather, gather_args, gather_text),
              "shared": Command("列出共享条目", shared, shared_args, shared_text),
              "tags": Command("已定义的标签，供 guide 的 tags 选用", tags, text=tags_text),
              "binding-plan": Command("生成定文模板或预览方案", binding_review.plan, binding_review.plan_args,
                                      binding_review.plan_text),
              "binding-apply": Command("应用用户已确认的定文方案", binding_review.apply, guide_routing.apply_args,
                                       lambda d: f"已应用定文方案 {d['token']}"),
              "tag-plan": Command("把当前方案写成模板文件，或预览给定方案", guide_routing.plan, guide_routing.plan_args,
                                  guide_routing.plan_text),
              "tag-apply": Command("落实本对话中用户已确认的分块方案", guide_routing.apply, guide_routing.apply_args,
                                   guide_routing.apply_text),
              "put": Command("写入一条共享条目 {key, data}", put, file_args, accepted_text),
              "drop": Command("删除一条共享条目或统筹的记录", drop, key_args,
                              lambda d: f"已删除 {d['key']}" if d["removed"] else f"没有 {d['key']}，未删除"),
              "reopen": Command("按提交记录退回第 2、3 阶段的一份成果，重新列为待办", reopen, reopen_args,
                                lambda d: f"已退回 {d['harness']} 的 {d['kind']}/{d['key']}，列为待办"),
              "reopen-shared": Command("退回本阶段的共享条目或统筹记录，重新列为待办", reopen_shared, reopen_shared_args,
                                       lambda d: f"已退回 {d['key']}，列为待办"),
              "ruling": Command("登记一条决定：私有条目的去向", ruling, file_args, accepted_text),
              "ask": Command("提交一个待用户裁决的问题", ask, file_args, accepted_text),
              "questions": Command("列问题，指定 ID 查看问题及裁定全文", questions_cmd, questions_args, questions_text),
              "applied": Command("登记某问题的用户裁定已落实到共享条目", apply, question_args,
                                 lambda d: f"已登记问题 {d['question']} 的裁定已落实"),
              "echoes": Command("跨行逐字复现的句子及规则覆盖", echoes, echoes_args, echoes_text),
              "validate": Command("校验全部共享条目", validate, text=problems_text),
              "reconcile": Command("对账：私有条目去向、规则决定、来源", reconcile, text=reconcile_text),
              "status": Command("本阶段进度与对账结果", status, text=status_text)},
    settings={"summary_max_chars": SUMMARY_MAX_CHARS},
)
