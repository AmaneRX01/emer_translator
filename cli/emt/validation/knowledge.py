"""Admission checks and explicitly requested audits of shared knowledge."""
import re
from emt.paths import KEY
from emt.stages import common
from emt.knowledge.view import live
from emt.validation.common import text_ok, strings
from emt.validation.reading import summary_problems

VISIBILITY_KEYS = ("spoiler_free", "reveal_after")
RULE_STATUSES = ("adopted", "unresolved")
SOURCE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*:[^\s]+")

def visibility_problems(store, value, label, required):
    if value in (None, {}) and not required:
        return []
    if not isinstance(value, dict) or len(value) != 1 or next(iter(value)) not in VISIBILITY_KEYS:
        return [f"{label}: visibility 必须是 {{\"spoiler_free\": true}} 或 {{\"reveal_after\": \"<块>\"}}"
                + ("" if required else "，或省略")]
    if "spoiler_free" in value and value["spoiler_free"] is not True:
        return [f"{label}: spoiler_free 只能是 true"]
    if "reveal_after" in value and store.block(value["reveal_after"]) is None:
        return [f"{label}: reveal_after 必须是存在的剧情块"]
    return []


def validate_term(name, data):
    problems = []
    if set(data) - {"source", "target", "note", "literal", "aliases", "avoid"} or not text_ok(data.get("source")) \
            or not text_ok(data.get("target")):
        problems.append("术语只能有 source、target、note、literal、aliases、avoid，且 source、target 为非空字符串")
    if data.get("source") != name:
        problems.append("术语键必须等于 source")
    for field in ("aliases", "avoid"):
        if field in data and (not strings(data[field]) or not data[field]):
            problems.append(f"{field} 必须是非空字符串数组")
    if data.get("target") in (data.get("avoid") or []):
        problems.append("avoid 不能包含 target")
    return problems


def validate_document(store, name, data):
    problems = []
    allowed = {"title", "body", "visibility"}
    if set(data) - allowed:
        problems.append(f"多余字段: {', '.join(sorted(set(data) - allowed))}")
    if not KEY.fullmatch(name):
        problems.append("文档名不能为空，不能含空白或 / \\ : #")
    if not text_ok(data.get("title")) or not text_ok(data.get("body")):
        problems.append("title、body 必须是非空字符串")
    return problems + visibility_problems(store, data.get("visibility"), "visibility", required=False)


def validate_rule(ctx, name, data):
    from emt.validation import rules as private
    problems = []
    kind = data.get("type")
    if kind != "fixed_term" and kind not in private.TYPES:
        return [f"type 只能是 {', '.join(private.TYPES)}"]
    required = ("id", "type", "status", "scope", "note", "refs", "sources", "visibility") + (
        ("members", "variants", "exclude", "target") if kind == "fixed_term" else private.SPECIFIC[kind])
    optional = ("topic", "supersedes", "guard", "applies_to") + (("target",) if kind == "exact_repetition" else ())
    from emt.validation.common import check_fields, check_refs
    if not check_fields(problems, data, required, optional):
        return problems
    from emt.validation.common import scope_problems
    problems += scope_problems(data.get("applies_to"))
    if kind == "fixed_term" and (not strings(data["variants"]) or not strings(data["exclude"])
                                 or not isinstance(data["target"], dict) or data["target"].get("status") != "binding"):
        problems.append("固定译名需要异写、排除行及定文")
    if data["id"] != name:
        problems.append("规则键必须等于 id")
    if data["status"] not in RULE_STATUSES:
        problems.append(f"status 只能是 {', '.join(RULE_STATUSES)}")
    for field in ("scope", "note"):
        if not text_ok(data[field]):
            problems.append(f"{field} 必须是非空字符串")
    check_refs(ctx, problems, data["refs"], "")
    if not strings(data["sources"]) or not all(SOURCE_KEY.fullmatch(s) for s in data["sources"]):
        problems.append("sources 必须是来源键数组（<harness>:<id>）；统筹自行补充的规则写 []")
    problems += visibility_problems(ctx.store, data["visibility"], "visibility", required=True)
    if "supersedes" in data and (not strings(data["supersedes"]) or not data["supersedes"] or name in data["supersedes"]):
        problems.append("supersedes 必须是非空的旧规则 id 数组，且不能取代自身")
    if "guard" in data and (data["guard"] is not True or kind != "information_reveal"):
        problems.append("guard 只能是 true，且只用于 information_reveal")
    # The rule's own binding check expects "confirmed"; shared rules bind only when adopted.
    view = {**data, "status": "confirmed" if data["status"] == "adopted" else data["status"]}
    private.check_rule_details(ctx, problems, kind, view, "rule")
    problems = [p.replace("只有 confirmed 的关系才能绑定中文", "只有 adopted 的规则才能绑定中文") for p in problems]
    if kind == "information_reveal" and not data.get("guard") and isinstance(data["visibility"], dict) \
            and isinstance(data.get("reveal"), dict):
        after, visible = data["reveal"].get("after"), data["visibility"]
        if visible.get("spoiler_free"):
            problems.append("未带 guard 的揭示规则不能 spoiler_free；揭示前的提醒另拆一条 guard 规则")
        elif after and "reveal_after" in visible and ctx.store.block(visible["reveal_after"]) is not None:
            seen = set(common.horizon(ctx, visible["reveal_after"]))
            if after not in seen:
                problems.append(f"规则在 {visible['reveal_after']} 可见，早于揭示块 {after}")
    return problems


def validate_synopsis(ctx, name, data):
    from emt.validation.common import check_fields
    problems = []
    if not check_fields(problems, data, ("summary", "refs", "sources")):
        return problems
    if ctx.store.block(name) is None:
        return ["梗概键必须是剧情块 ID"]
    problems += summary_problems(ctx, name, data["summary"], data["refs"], set(common.horizon(ctx, name)))
    if not strings(data["sources"]) or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*:" + re.escape(name), s)
                                                  for s in data["sources"]):
        problems.append(f"sources 必须是 <阅读 harness>:{name} 形式的数组（据原文自写时为 []）")
    return problems


def validate_entry(ctx, key, data):
    kind, _, name = key.partition(":")
    if not isinstance(data, dict):
        return ["内容必须是 JSON 对象"]
    if not name:
        return ["键名不能为空"]
    if kind == "term":
        return validate_term(name, data)
    if kind == "world":
        return validate_document(ctx.store, name, data)
    if kind == "rule":
        return validate_rule(ctx, name, data)
    if kind == "synopsis":
        return validate_synopsis(ctx, name, data)
    return [f"未知的知识种类 {kind}；可写 term、world、rule、synopsis（翻译指导是 guides/ 下的文件，用 guide:<文件> 写入）"]


def validate(ctx):
    """Problems across all live shared entries: each entry, ids, avoided terms, synopsis coverage."""
    store = ctx.store
    problems = []
    for kind in ("term", "world", "rule", "synopsis"):
        for name, item in live(store, kind).items():
            problems += [f"{kind}:{name}: {p}" for p in validate_entry(ctx, f"{kind}:{name}", item["data"])]
    rules = live(store, "rule")
    for name, item in rules.items():
        for old in item["data"].get("supersedes", []) or []:
            if old in rules:
                problems.append(f"rule:{name}: 被取代的规则 {old} 仍然存在")
    avoid = {a: t["data"]["target"] for t in live(store, "term").values() for a in t["data"].get("avoid", [])}
    texts = [(f"world:{n}", i["data"].get("body", "")) for n, i in live(store, "world").items()]
    texts += [(f"synopsis:{n}", i["data"].get("summary", "")) for n, i in live(store, "synopsis").items()]
    for n, i in rules.items():
        d = i["data"]
        texts += [(f"rule:{n}", d.get("note", "")), (f"rule:{n}", d.get("scope", "")),
                  (f"rule:{n}", (d.get("target") or {}).get("text", ""))]
    for where, text in texts:
        for word, target in avoid.items():
            if isinstance(text, str) and word in text:
                problems.append(f"{where}: 含落选译名“{word}”（应为“{target}”）")
    synopses = live(store, "synopsis")
    if synopses:
        missing = [b["id"] for b in store.blocks() if b["id"] not in synopses]
        if missing:
            problems.append(f"项目梗概缺少 {len(missing)} 块: {' '.join(missing[:20])}" + (" …" if len(missing) > 20 else ""))
    return problems
