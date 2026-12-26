"""User commands for stage 7 review (rule on bindings, decide rows) and the current final text."""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from emt.errors import ToolError
from emt.validation.translations import check_rows
from emt.database import records
from emt.consistency import inputs as consistency
from emt.database.project_lock import locked
from emt.validation.common import read_json, strings, text_ok
from emt.validation import knowledge as knowledge_validation


def _decision_commands(group):
    init = group.add_parser("init", help="登记：blocks、core、alternatives（轨道名，如 rewrite:argon、channel:prod-ast）、overrides（块→轨道）")
    init.add_argument("name")
    init.add_argument("--plan", type=Path, required=True)
    add = group.add_parser("add-blocks", help="向已有定稿计划追加块，沿用轨道、定文配置和已有裁定")
    add.add_argument("name")
    add.add_argument("--block", required=True, action="append")
    remove = group.add_parser("remove-blocks", help="从定稿计划移除块，保留审核标记与已有定稿")
    remove.add_argument("name")
    remove.add_argument("--block", required=True, action="append")
    for action, text in (("status", "各块的标记与定稿进度"), ("check", "全部行都有有效定稿；否则退出 1")):
        a = group.add_parser(action, help=text)
        a.add_argument("name")
        if action == "check":
            a.add_argument("--block", action="append", help="只检查选中块的定稿完成情况，可重复")
            a.add_argument("--row", action="append", help="只检查该块中的指定行，可重复")
    inspect = group.add_parser("inspect", help="检查所选范围能否定稿，不写入裁定")
    inspect.add_argument("name")
    inspect.add_argument("--block", required=True, action="append")
    inspect.add_argument("--row", action="append", help="可重复；缺省为本块")
    rule = group.add_parser("rule", help="裁决一条定文规则的扫描结果（suspect/conflict 或现选未含定文时必需）")
    rule.add_argument("name")
    rule.add_argument("rule")
    rule.add_argument("--reason", required=True)
    target = group.add_parser("target", help="修改一条共享规则的定文")
    target.add_argument("name")
    target.add_argument("rule")
    target.add_argument("--text", required=True)
    target.add_argument("--note", default="")
    put = group.add_parser("set", help="一行的定稿：采用某轨道的文字，或直接写入")
    put.add_argument("name")
    put.add_argument("row")
    how = put.add_mutually_exclusive_group(required=True)
    how.add_argument("--use", metavar="轨道")
    how.add_argument("--text")
    put.add_argument("--note", default="")
    confirm = group.add_parser("confirm", help="确认一块（或其中几行）：未单独定稿的行采用现选文字")
    confirm.add_argument("name")
    confirm.add_argument("--block", required=True, action="append", help="可重复以确认多个块")
    confirm.add_argument("--row", action="append")
    confirm.add_argument("--allow-stale", action="store_true", help="人工复核后允许确认依据已变的现选译文")


def add_parsers(sub):
    fin = sub.add_parser("review", help="第七阶段检查与分批定稿").add_subparsers(dest="action", required=True)
    _decision_commands(fin)
    from emt.commands.harness import RUNNERS
    readers = fin.add_parser("readers", help="按剧情视野生成相互隔离的中文通读任务")
    readers.add_argument("name")
    readers.add_argument("--create", action="store_true", help="创建或复用一个中文通读 harness")
    readers.add_argument("--reader", help="已有多个完整通读 harness 时选择共用的一个")
    readers.add_argument("--runner", action="append", choices=RUNNERS, help="创建时选用的 runner，缺省为全部")
    accept = fin.add_parser("accept", help="批量接受：语义、结构都为绿且无第一类红黄、定文就绪的行采用受审文字")
    accept.add_argument("name")
    accept.add_argument("--block", action="append", help="缺省为全部块")
    speaker = fin.add_parser("speaker", help="按人物视图：同一说话人在全作中的台词、受审文字与标记")
    speaker.add_argument("name")
    speaker.add_argument("speaker")
    end = sub.add_parser("end", help="当前终稿与导出").add_subparsers(dest="action", required=True)
    for action in ("show", "check"):
        p=end.add_parser(action)
        p.add_argument("name")
        p.add_argument("--language")
        p.add_argument("--edition", help="某个改写版本；缺省为原作")
    eset=end.add_parser("set",help="修改当前终稿")
    eset.add_argument("name")
    eset.add_argument("row")
    eset.add_argument("--language")
    how=eset.add_mutually_exclusive_group(required=True)
    how.add_argument("--use")
    how.add_argument("--text")
    export=end.add_parser("export",help="导出与相关输入一致的当前终稿")
    export.add_argument("name")
    export.add_argument("--language")
    export.add_argument("--out",type=Path,required=True)
    export.add_argument("--edition", help="导出某个改写版本；缺省导出原作")


def run(layout, store, args):
    from emt.stages.purify import Purify
    if args.group == "end":
        from emt.workflows import products
        return products.run(store, args)
    stage = "review"
    if args.action == "readers":
        with locked(store.path) if args.create else nullcontext():
            return reader_paths(layout, store, args)
    if args.action == "init":
        with locked(store.path):
            plan = read_json(args.plan)
            if not isinstance(plan, dict):
                raise ToolError("定稿计划必须是 JSON 对象")
            blocks = [b["id"] for b in store.blocks()]
            if plan.get("blocks") == "all":
                plan["blocks"] = blocks
            if not isinstance(plan.get("blocks"), list) or not plan["blocks"] or any(b not in blocks for b in plan["blocks"]):
                raise ToolError("blocks 必须是非空的剧情块数组")
            if len(set(plan["blocks"])) != len(plan["blocks"]):
                raise ToolError("blocks 中不能包含重复的剧情块")
            if not plan.get("core") or not plan.get("alternatives"):
                raise ToolError("须有 core 与至少一个 alternatives")
            if not text_ok(plan["core"]) or not isinstance(plan["alternatives"], list) or not all(map(text_ok, plan["alternatives"])):
                raise ToolError("core 须是轨道名，alternatives 须是轨道名数组")
            per_block = plan.get("block_alternatives", {})
            if not isinstance(per_block, dict) or any(
                    b not in plan["blocks"] or not isinstance(v, list) or not v or not all(map(text_ok, v)) for b, v in per_block.items()):
                raise ToolError("block_alternatives 须是 {计划内的块: [轨道名, ...]}，每块至少一个备选")
            overrides = plan.get("overrides", {})
            if not isinstance(overrides, dict) or any(b not in plan["blocks"] or not text_ok(v) for b, v in overrides.items()):
                raise ToolError("overrides 须是 {计划内的块: 轨道名}")
            data = {"blocks": plan["blocks"], "core": plan["core"], "alternatives": plan["alternatives"],
                    "block_alternatives": per_block, "overrides": overrides, "checks": plan.get("checks", {})}
            return {"token": store.put_config(f"purify:{stage}", data)}
    if args.action == "remove-blocks":
        with locked(store.path):
            p = Purify(store)
            if not args.block or not strings(args.block):
                raise ToolError("请选择要移除的审核块")
            selected = set(args.block)
            removed = [b for b in p.data["blocks"] if b in selected]
            blocks = [b for b in p.data["blocks"] if b not in selected]
            if removed:
                store.put_config(f"purify:{stage}", {**p.data, "blocks": blocks})
            return {"removed": removed, "total": len(blocks)}
    if args.action == "add-blocks":
        with locked(store.path):
            p = Purify(store)
            order = {b["id"]: i for i, b in enumerate(store.blocks())}
            if not isinstance(args.block, list) or not args.block or any(not isinstance(b, str) or b not in order for b in args.block):
                raise ToolError("请选择已有剧情块")
            # The stored plan keeps blocks now excluded from the source: a restored block stays in review.
            added = sorted(set(args.block) - set(p.data["blocks"]), key=order.__getitem__)
            ords = dict(store.conn.execute("SELECT id, ord FROM block"))
            blocks = sorted([*p.data["blocks"], *added], key=lambda b: ords.get(b, float("inf")))
            if added:
                store.put_config(f"purify:{stage}", {**p.data, "blocks": blocks})
            return {"added": added, "total": len(blocks)}
    p = Purify(store)
    if args.action == "status":
        return status(store, p)
    if args.action == "check":
        problems = check(store, p, getattr(args, "block", None), getattr(args, "row", None))
        return {"complete": not problems, "problems": problems}, 1 if problems else 0
    if args.action == "inspect":
        result = inspect_scope(store, p, args.block, args.row)
        return {k: v for k, v in result.items() if k not in ("texts", "pending", "blocking")}
    if args.action == "rule":
        if args.rule not in p.bound_rules():
            raise ToolError(f"{args.rule} 不是 当前知识中带定文的 adopted 规则")
        from emt.database.dependencies import binding_value
        from emt.consistency.inputs import source_signature as ref
        binding = p.bound_rules()[args.rule]
        members = {m["id"]: {"ref": binding_value(binding, m["id"]), "source_signature": ref(store, m["id"])}
                   for m in binding.get("members", [])}
        store.put_knowledge(f"purifyrule:{stage}:{args.rule}", None, {"reason":args.reason,"members":members},actor="user")
        return {"rule":args.rule,"recorded":True}
    if args.action == "target":
        return publish_target(store, p, args.rule, args.text, args.note)
    if args.action == "set":
        return set_row(store, p, args.row, args.use, args.text, args.note, stage)
    if args.action == "accept":
        return accept(store, p, p.blocks if args.block is None else args.block, stage)
    if args.action == "speaker":
        return speaker_view(store, p, args.speaker)
    return confirm(store, p, args.block, args.row, stage, getattr(args, "expected", None),
                   getattr(args, "allow_stale", False))


def reader_paths(layout, store, args):
    from emt import stages
    from emt.commands.harness import RUNNERS, next_id
    from emt.workflows import readers
    from emt.database.translations import language_of

    config = store.config_item("purify:review")
    scope = config["data"]["blocks"] if config else None
    paths, problems = readers.plan_paths(store, scope)
    problems = list(problems)
    if args.create and config is None:
        problems.append("尚未登记定稿计划（review init），请选择审阅使用的译文轨道")
    result = {"configured": config is not None, "harness": None, "paths": paths, "problems": problems}
    if problems:
        return result, 1

    stage = stages.get("review").as_role("reader")
    existing = {h["id"]: h for h in store.harnesses()}
    candidates = {h["id"]: h for h in existing.values() if h["stage"] == stage.name and h["status"] == "active"
                  and h["data"].get("role") == "reader"}
    if args.reader is not None:
        if args.reader not in candidates:
            raise ToolError("--reader 须指定一个已启用的完整通读 harness")
        reg = candidates[args.reader]
    elif len(candidates) > 1:
        raise ToolError("已登记多个通读 harness，请用 --reader 选定共用的一个")
    else:
        reg = next(iter(candidates.values()), None)
    if args.create and reg is None and paths:
        import harness_gen
        hid = "reader" if "reader" not in existing else next_id(store)
        harness_gen.create(layout, store, args.name, stage, hid, sorted(set(args.runner or RUNNERS)), {"role": "reader"})
        reg = store.harness(hid)
    done = {}
    if reg is not None:
        result["harness"] = {"id": reg["id"], "directory": reg["path"], "entry": f"python ./{stage.command}.py"}
        done = store.current_block_texts(f"reader:{reg['id']}", language_of(store), [b for p in paths for b in p["blocks"]])
    result["paths"] = readers.with_progress(store, paths, done)
    return result, 0


def block_of(store, p, rid):
    located = store.row_blocks([rid])
    if located.get(rid) not in p.blocks:
        raise ToolError(f"{rid} 不在本次范围内")
    return located[rid]


def marks_for(store, rows):
    return [m["id"] for m in records.current_marks(store, anchors=[f"row:{r}" for r in rows])
            if m["class"] in ("binding", "cross", "semantic", "structure")]


def set_row(store, p, rid, use, text, note, stage):
    block = block_of(store, p, rid)
    if use:
        current = records.current_texts(store, use, [rid])
        if rid not in current:
            raise ToolError(f"轨道 {use} 没有 {rid} 的文字")
        tid = current[rid]["id"]
    else:
        from emt.documents.guides import binding_ignored
        rows = [r for r in store.rows(block) if r["id"] == rid]
        problems, _ = check_rows(store, rows, [{"id": rid, "target": text}],
                                 (p.data.get("checks") or {}).get("residual"), binding_ignored(store, block))
        if problems:
            raise ToolError("未通过检查：\n" + "\n".join(problems))
        records.put_texts(store, "user", stage, None, [{"row": rid, "body": text}], "user")
        tid = records.current_texts(store, "user", [rid])[rid]["id"]
    records.decide(store, stage, [{"anchor": f"row:{rid}", "text": tid, "note": note, "marks": marks_for(store, [rid])}], "user")
    return {"row": rid, "text": tid}


def selected_blocks(p, blocks, rows):
    blocks = [blocks] if isinstance(blocks, str) else blocks
    if not isinstance(blocks, list) or not blocks or not all(isinstance(b, str) and b in p.blocks for b in blocks):
        raise ToolError("请选择定稿计划内的剧情块")
    if len(set(blocks)) != len(blocks):
        raise ToolError("选中的剧情块重复")
    if rows is not None and len(blocks) != 1:
        raise ToolError("按行选择时请指定一个剧情块")
    return blocks


@consistency.cached
def inspect_scope(store, p, blocks, rows):
    blocks = selected_blocks(p, blocks, rows)
    pending, problems, blocking, stale_rows, texts = [], [], [], [], {}
    for block in blocks:
        chosen = p.select_rows(block, rows)
        base = p.base(block)
        decided = records.current_decisions(store, [f"row:{r}" for r in chosen])
        remaining = [r for r in chosen if f"row:{r}" not in decided]
        pending.extend(remaining)
        binding = p.binding_problems(set(remaining))
        problems.extend(binding)
        blocking.extend(binding)
        for rid in chosen:
            candidate = base.get(rid)
            texts[rid] = candidate["id"] if candidate else None
        for rid in remaining:
            candidate = base.get(rid)
            problem = candidate_problem(store, rid, candidate)
            if problem:
                problems.append(problem)
                if candidate:
                    stale_rows.append(rid)
                else:
                    blocking.append(problem)
    return {"blocks": blocks, "selected": len(texts), "already_decided": len(texts) - len(pending),
            "pending": pending, "texts": texts, "token": consistency.value_signature(texts),
            "ready": not problems, "problems": problems, "blocking": blocking, "stale": stale_rows}


def candidate_stale(store, rid, candidate):
    from emt.database.dependencies import stale
    return bool(candidate and (candidate["source_signature"] != consistency.source_signature(store, rid)
                               or stale(store, f"text:{candidate['id']}", 1)))


def candidate_problem(store, rid, candidate):
    if not candidate:
        return f"{rid}: 没有现选译文"
    if candidate_stale(store, rid, candidate):
        return f"{rid}: 译文依据已变，请先复核译文"
    return None


def confirm(store, p, block, rows, stage, expected=None, allow_stale=False):
    from emt.errors import Conflict
    with locked(store.path):
        batch = inspect_scope(store, p, block, rows)
        if expected is not None and expected != batch["texts"] and expected != batch["token"]:
            raise Conflict("所选译文已变化，请重新核对后定稿")
        problems = batch["blocking"] if allow_stale else batch["problems"]
        if problems:
            raise ToolError("\n".join(problems))
        marks = {}
        for m in records.current_marks(store, anchors=[f"row:{r}" for r in batch["pending"]]):
            if m["class"] in ("binding", "cross", "semantic", "structure"):
                marks.setdefault(m["anchor"], []).append(m["id"])
        items = [{"anchor": f"row:{r}", "text": batch["texts"][r], "marks": marks.get(f"row:{r}", [])}
                 for r in batch["pending"]]
        if items:
            records.decide(store, stage, items, "user")
        result = {"blocks": batch["blocks"], "confirmed": batch["selected"], "newly_decided": len(items)}
        if len(batch["blocks"]) == 1:
            result["block"] = batch["blocks"][0]
        return result


def publish_target(store, p, rule, text, note):
    from types import SimpleNamespace
    with locked(store.path):
        item = store.knowledge_item(f"rule:{rule}")
        if item is None or (item["data"].get("target") or {}).get("status") != "binding" or item["data"].get("status") != "adopted":
            raise ToolError(f"{rule} 不是已采纳（adopted）、带 binding 定文的共享规则")
        data = {**item["data"], "target": {**item["data"]["target"], "text": text}}
        if isinstance(note, str) and note.strip():
            data["note"] = note.strip()
        problems = knowledge_validation.validate_entry(SimpleNamespace(store=store), f"rule:{rule}", data)
        if problems:
            raise ToolError("\n".join(problems))
        store.put_knowledge(f"rule:{rule}", None, data, actor="user", expected_rev=item["rev"])
    return {"rule": rule, "updated": True}


@consistency.cached
def status(store, p):
    from emt.database import translations
    rows = {b: [r["id"] for r in p.rows(b)] for b in p.blocks}
    translations.prefetch(store, [r for ids in rows.values() for r in ids], translations.language_of(store))
    out = []
    for b, ids in rows.items():
        decided = records.current_decisions(store, [f"row:{r}" for r in ids])
        marks = records.current_marks(store, anchors=[f"row:{r}" for r in ids])
        cross = [m for m in marks if m["class"] == "cross"]
        out.append({"block": b, "rows": len(ids), "decided": len(decided), "open": len(triage(store, p, b, marks)[1]),
                    "cross": {c: sum(m["level"] == c for m in cross) for c in ("green", "yellow", "red")},
                    "binding_pending": len(p.binding_problems(set(ids)))})
    return {"blocks": out}


@consistency.cached
def check(store, p, block=None, rows=None):
    """Every row decided. A user's decision settles its row; unsettled bindings only block undecided rows
    (``confirm`` already refuses to decide a row whose binding is not settled)."""
    problems, undecided = [], set()
    if rows is not None and block is None:
        raise ToolError("指定行时必须提供 --block")
    for b in (selected_blocks(p, block, rows) if block is not None else p.blocks):
        ids = p.select_rows(b, rows)
        decided = records.current_decisions(store, [f"row:{r}" for r in ids])
        missing = [r for r in ids if f"row:{r}" not in decided]
        undecided.update(missing)
        if missing:
            problems.append(f"{b}: {len(missing)} 行尚未定稿")
    return p.binding_problems(undecided) + problems


def accept(store, p, blocks, stage):
    """Decide the text under review for rows whose audits are both green, without class-1 red/yellow."""
    with locked(store.path):
        items, skipped = green_rows(store, p, selected_blocks(p, blocks, None))
        if items:
            records.decide(store, stage, items, "user")
        return {"accepted": len(items), "left_for_user": skipped}


@consistency.cached
def green_rows(store, p, blocks):
    from emt.database import translations
    translations.prefetch(store, [r["id"] for b in blocks for r in p.rows(b)], translations.language_of(store))
    items, skipped = [], 0
    for block in blocks:
        accepted, left = triage(store, p, block)
        items += accepted
        skipped += len(left)
    return items, skipped


@consistency.cached
def triage(store, p, block, marks=None):
    """Split one block's undecided rows: decisions accepting the text under review for rows whose audits are both
    green, with no red or yellow, a settled binding and a consistent text; and, in order, the rows left for the user.
    ``marks``: the block's current row marks when the caller has read them."""
    base = p.base(block)
    by_row = {}
    for m in records.current_marks(store, anchors=[f"row:{r}" for r in base]) if marks is None else marks:
        by_row.setdefault(m["anchor"][4:], []).append(m)
    bind = p.binding_issues(set(base))
    ids = [r["id"] for r in p.rows(block)]
    decided = records.current_decisions(store, [f"row:{r}" for r in ids])
    items, left = [], []
    for rid in ids:
        if f"row:{rid}" in decided:
            continue
        if rid not in base:
            left.append(rid)
            continue
        ms = by_row.get(rid, [])
        current = [m for m in ms if records.mark_consistent(store,m,base[rid])]
        green = {c for c in ("semantic", "structure") if any(m["class"] == c and m["level"] == "green" for m in current)}
        doubt = any(m["class"] in ("cross", "semantic", "structure") and m["level"] in ("yellow", "red") for m in current)
        if green == {"semantic", "structure"} and not doubt and rid not in bind and not candidate_problem(store, rid, base[rid]):
            items.append({"anchor": f"row:{rid}", "text": base[rid]["id"],
                          "marks": [m["id"] for m in current if m["class"] in ("binding", "cross", "semantic", "structure")]})
        else:
            left.append(rid)
    return items, left


def speaker_view(store, p, speaker):
    """Every line of one speaker across the work, with its text under review and current marks."""
    blocks = set(p.blocks)
    lines = [r for r in store.conn.execute("SELECT r.id, r.block, r.text FROM row r JOIN block b ON b.id = r.block "
                                           "WHERE r.active AND b.active AND r.speaker_id IS ? ORDER BY b.ord, r.ord", (speaker,)) if r["block"] in blocks]
    anchors = [f"row:{r['id']}" for r in lines]
    decided = records.current_decisions(store, anchors)
    marks = {}
    for m in records.current_marks(store, anchors=anchors):
        marks.setdefault(m["anchor"][4:], []).append(m)
    out = []
    for r in lines:
        base = p.base(r["block"]).get(r["id"])
        out.append({"id": r["id"], "block": r["block"], "source": r["text"], "text": base["body"] if base else None,
                    "decided": f"row:{r['id']}" in decided,
                    "marks": [{"class": m["class"], "level": m["level"], "reason": m["reason"]} for m in marks.get(r["id"], [])
                              if records.mark_consistent(store,m,base)]})
    return {"speaker": speaker, "rows": out}
