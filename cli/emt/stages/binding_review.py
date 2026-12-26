"""Pre-translation review of glossary names and repeated wording."""
from emt.database.project_lock import locked
from emt.database.source_delta import token
from emt.documents.files import write_json
from emt.documents.guides import binding_ignored
from emt.errors import ToolError
from emt.serialization import digest, dumps
from emt.stages import common
from emt.validation.common import text_ok
from emt.validation.knowledge import validate_entry

TEMPLATE = "binding-template.json"
PENDING = "首次翻译前请在第四阶段完成定文审议（binding-plan、binding-apply），零定文也须确认"


def plan_args(parser):
    parser.add_argument("file", nargs="?", help="省略时生成定文审议模板")


def inputs(store):
    return {i["key"]: i["data"] for prefix in ("term:", "rule:")
            for i in store.knowledge_items(prefix)}


def fingerprint(store):
    return digest(token(store), dumps(inputs(store)))


def status(store):
    meta = store.technical_meta()
    if not meta.get("binding_review_required"):
        return "legacy"
    if store.config_item("loop:translate"):
        return "started"
    receipt = meta.get("binding_review")
    if not receipt:
        return "pending"
    return "applied" if receipt.get("state") == fingerprint(store) else "pending"


def require_review(store, blocks):
    state = status(store)
    if state == "pending":
        raise ToolError(PENDING)
    if state == "applied":
        covered = store.technical_meta()["binding_review"]["blocks"]
        if covered and not any(b in covered and not binding_ignored(store, b) for b in blocks):
            raise ToolError("首批须包含至少一个未忽略定文的命中块：" + " ".join(covered))


def fixed_key(name):
    return "rule:fixed-" + digest(name)


def template(data):
    result = {}
    for key, d in data.items():
        if d.get("type") == "fixed_term" and (
                key != fixed_key(d["scope"]) or "term:" + d["scope"] not in data):
            raise ToolError(f"{key} 缺少对应术语，请恢复术语并重新审议")
        if key.startswith("term:"):
            fixed = data.get(fixed_key(d["source"]), {})
            result[key] = {"decision": "bind" if fixed else "pending", "text": d["target"],
                           "variants": fixed.get("variants", []), "exclude": fixed.get("exclude", [])}
        elif d["type"] == "exact_repetition" and d["status"] == "adopted":
            target = d.get("target") or {}
            result[key] = {"decision": "bind" if target.get("status") == "binding" else "pending",
                           "text": target.get("text", "")}
    return result


def fixed_rule(name, choice, rows):
    variants, exclude = choice["variants"], choice["exclude"]
    for values in (variants, exclude):
        if not isinstance(values, list) or not all(map(text_ok, values)) or len(set(values)) != len(values):
            raise ToolError(f"{name} 的 variants、exclude 须为无重复的非空字符串列表")
    if name in variants:
        raise ToolError(f"{name} 的异写重复了原词")
    words = sorted([name, *variants], key=len, reverse=True)
    hits = {rid: next(w for w in words if w in text) for rid, text in rows.items()
            if any(w in text for w in words)}
    if set(exclude) - hits.keys() or any(not any(w in s for s in rows.values()) for w in variants):
        raise ToolError(f"{name} 有未命中的异写或无效排除行")
    members = [{"id": rid, "quote": word} for rid, word in hits.items() if rid not in exclude]
    return {"id": fixed_key(name).split(":")[1], "type": "fixed_term", "status": "adopted",
            "scope": name, "note": "固定译名", "variants": variants, "exclude": exclude,
            "refs": [m["id"] for m in members], "members": members, "sources": [],
            "visibility": {"spoiler_free": True}, "target": {"status": "binding", "text": choice["text"]}}


def preview(ctx, proposal):
    store = ctx.store
    data = inputs(store)
    expected = template(data)
    if not isinstance(proposal, dict) or proposal.keys() != expected.keys():
        raise ToolError("候选必须完整且无多余项，请重新生成 binding-plan 模板")
    homes, rows = {}, {}
    for block in store.blocks():
        for row in store.rows(block["id"]):
            if row.get("translatable", True):
                homes[row["id"]] = block["id"]
                rows[row["id"]] = row["text"]
    changes, seen, candidates, covered = {}, {}, {}, set()
    for key, spec in expected.items():
        c = proposal[key]
        if not isinstance(c, dict) or c.keys() != spec.keys() or c["decision"] not in ("bind", "keep"):
            raise ToolError(f"{key} 请明确选择 bind 或 keep，并保留模板字段")
        bind = c["decision"] == "bind"
        if not isinstance(c["text"], str) or (bind and not text_ok(c["text"])):
            raise ToolError(f"{key} 缺少定文")
        if not bind and c["text"] != spec["text"]:
            raise ToolError(f"{key} 保留原状时请勿改写 text")
        d = data[key]
        if key.startswith("term:"):
            dest = fixed_key(d["source"])
            if dest in data and data[dest].get("type") != "fixed_term":
                raise ToolError(f"{dest} 规则名冲突")
            rule = fixed_rule(d["source"], c, rows)
            if bind:
                changes[key] = {**d, "target": c["text"]}
                changes[dest] = rule
            elif dest in data:
                changes[dest] = None
        else:
            dest, rule = key, dict(d)
            if bind:
                rule["target"] = {"status": "binding", "text": c["text"]}
            elif spec["decision"] == "bind":
                rule["target"] = {"status": "provisional", "text": c["text"]}
            if bind or spec["decision"] == "bind":
                changes[key] = rule
        members = [m for m in rule["members"] if m["id"] in homes]
        blocks = sorted({homes[m["id"]] for m in members})
        candidates[key] = {**c, "members": members, "blocks": blocks, "before": spec["text"]}
        if bind:
            if not members:
                raise ToolError(f"{key} 无可译命中行")
            covered.update(blocks)
            for m in members:
                pair = m["id"], m["quote"]
                if seen.setdefault(pair, c["text"]) != c["text"]:
                    raise ToolError(f"{key} 在 {pair} 有冲突定文")
    for key, d in changes.items():
        if d is not None and (errors := validate_entry(ctx, key, d)):
            raise ToolError(key + " " + " ".join(errors))
    review = {"candidates": candidates, "blocks": sorted(covered)}
    review["token"] = digest(fingerprint(store), dumps(review))
    return review, changes


def plan(ctx, args):
    with locked(ctx.store.path):
        if args.file is None:
            current = template(inputs(ctx.store))
            write_json(ctx.dir / TEMPLATE, current)
            return {"file": TEMPLATE, "template": current}
        return preview(ctx, common.read_submission(ctx, args.file))[0]


def plan_text(data):
    if "template" in data:
        return f"已写入 {TEMPLATE}，共 {len(data['template'])} 项。另存并逐项选择 bind 或 keep 后预览。"
    lines = [f"预览编号：{data['token']}", "bind 固定措辞，keep 不强制（已绑定的将解除）"]
    for key, c in data["candidates"].items():
        lines.append(f"{key} {c['decision']} {c['before']} → {c['text']} | {len(c['members'])} 行 | "
                     + " ".join(c["blocks"]))
        if c.get("exclude"):
            lines.append("排除行：" + " ".join(c["exclude"]))
        lines.append(" ".join(f"{m['id']}「{m['quote']}」" for m in c["members"]))
    return "\n".join(lines + ["定文覆盖块：" + (" ".join(data["blocks"]) or "无（零定文）")])


def apply(ctx, args):
    store = ctx.store
    proposal = common.read_submission(ctx, args.file)
    with store.tx(ctx.actor, "binding.review", args.confirmed, proposal) as conn:
        if status(store) in ("legacy", "started"):
            raise ToolError("仅新项目首次登记翻译前可应用定文方案")
        review, changes = preview(ctx, proposal)
        if review["token"] != args.confirmed:
            raise ToolError("预览已变化，请重新运行 binding-plan 并取得用户确认")
        for key, value in changes.items():
            if key.startswith("rule:"):
                ruling = "ruling:binding-" + digest(key)
                old = store.knowledge_item(ruling)
                if old and old["data"].get("product") != key:
                    raise ToolError(f"{ruling} 已用于其他决定")
                if value:
                    store.put_knowledge(ruling, None, {"product": key, "category": "user_ruling",
                                        "sources": [], "reason": "用户确认定文方案 " + args.confirmed}, actor="user")
                elif old:
                    store.put_knowledge(ruling, None, deleted=True, actor="user")
            store.put_knowledge(key, None, value, deleted=value is None, actor="user")
        receipt = {"state": fingerprint(store), "token": args.confirmed, "blocks": review["blocks"]}
        conn.execute("INSERT OR REPLACE INTO meta VALUES ('binding_review', ?)", (dumps(receipt),))
    return {"applied": True, **receipt}
