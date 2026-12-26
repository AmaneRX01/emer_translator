"""Stage 3 rules: independent consistency constraints and style, grounded in search evidence.

A rules harness continues one reading harness (``harness create --from``): it reads that reader's
summaries and private world, never another harness's. Every rule cites saved searches, which the
check replays; nothing from the source is copied into the submission.
"""
from __future__ import annotations

import re

from emt.knowledge import evidence
from emt.validation.common import check_fields, check_refs, check_text, check_strings, rows_text, topic_of

TYPES = ("exact_repetition", "concept_consistency", "difference_protection", "information_reveal")
STATUSES = ("proposed", "confirmed", "unresolved")
SPECIFIC = {"exact_repetition": ("members",), "concept_consistency": ("concept", "variants"),
            "difference_protection": ("members",), "information_reveal": ("reveal",)}
RULE_ID = re.compile(r"[A-Za-z0-9._-]+")

STYLE_KINDS = ("translation", "voice")  # stage 3 style proposals: overall translation style, or a speaker's voice


def _common_fields(ctx, problems, item, label, refs_may_be_empty=False):
    if not isinstance(item["id"], str) or not RULE_ID.fullmatch(item["id"]):
        problems.append(f"{label}.id 必须是由字母、数字、点、下划线、连字符组成的稳定 id")
    if item["status"] not in STATUSES:
        problems.append(f"{label}.status 只能是 {', '.join(STATUSES)}")
    check_text(problems, item["scope"], f"{label}.scope")
    check_text(problems, item["note"], f"{label}.note")
    if refs_may_be_empty and item["refs"] == []:
        return
    check_refs(ctx, problems, item["refs"], f"{label}.")


def _members(ctx, problems, value, label, distinct):
    """Fixed terms may occur once. Other relations require distinct rows or quotes."""
    minimum = 1 if distinct == "fixed" else 2
    if not isinstance(value, list) or len(value) < minimum:
        problems.append(f"{label} 至少需要 {minimum} 个关联原文片段")
        return
    texts = rows_text(ctx, ctx.store.row_blocks([m.get("id") for m in value if isinstance(m, dict) and isinstance(m.get("id"), str)]))
    seen, rows, quotes = set(), set(), set()
    for i, m in enumerate(value):
        where = f"{label}[{i}]"
        if not check_fields(problems, m, ("id", "quote"), where=f"{where} "):
            continue
        if m["id"] not in texts:
            problems.append(f"{where}.id 不是存在的消息")
            continue
        if not check_text(problems, m["quote"], f"{where}.quote"):
            continue
        if m["quote"] not in texts[m["id"]]:
            problems.append(f"{where}.quote 不是该行的原文片段")
        if (m["id"], m["quote"]) in seen:
            problems.append(f"{where} 关联片段重复")
        seen.add((m["id"], m["quote"]))
        rows.add(m["id"])
        quotes.add(m["quote"])
    if len(seen) == len(value):
        if distinct == "rows" and len(rows) < 2:
            problems.append(f"{label} 必须来自至少 2 个不同原文行；同一行内的片段不构成复现")
        if distinct == "quotes" and len(quotes) < 2:
            problems.append(f"{label} 必须至少有 2 种不同写法；相同写法不构成需要保护的差异")


def check_rule_details(ctx, problems, kind, rule, label):
    if kind == "fixed_term":
        _members(ctx, problems, rule["members"], f"{label}.members", "fixed")
    if kind in ("exact_repetition", "difference_protection"):
        _members(ctx, problems, rule["members"], f"{label}.members",
                 "quotes" if kind == "difference_protection" else "rows")
    if kind == "concept_consistency":
        check_text(problems, rule["concept"], f"{label}.concept")
        check_strings(problems, rule["variants"], f"{label}.variants")
    if "target" in rule:
        target = rule["target"]
        if check_fields(problems, target, ("status", "text"), where=f"{label}.target "):
            if target["status"] not in ("provisional", "binding"):
                problems.append(f"{label}.target.status 只能是 provisional, binding")
            check_text(problems, target["text"], f"{label}.target.text")
            if target["status"] == "binding" and rule["status"] != "confirmed":
                problems.append(f"{label}: 只有 confirmed 的关系才能绑定中文")
    if kind == "information_reveal":
        reveal = rule["reveal"]
        if check_fields(problems, reveal, ("routes", "characters", "after", "condition"), where=f"{label}.reveal "):
            check_strings(problems, reveal["routes"], f"{label}.reveal.routes")
            check_strings(problems, reveal["characters"], f"{label}.reveal.characters")
            if reveal["after"] is not None and (not isinstance(reveal["after"], str) or ctx.store.block(reveal["after"]) is None):
                problems.append(f"{label}.reveal.after 必须是存在的剧情块 ID 或 null")
            check_text(problems, reveal["condition"], f"{label}.reveal.condition")


def _ids(content, field):
    items = content.get(field) if isinstance(content, dict) else None
    return [i["id"] for i in items or [] if isinstance(i, dict) and isinstance(i.get("id"), str)]


def _duplicate_ids(ctx, kind, topic, ids):
    """Rule and style-entry ids share one namespace per harness."""
    problems = [f"id {i} 在本文件中重复" for i in sorted({i for i in ids if ids.count(i) > 1})]
    for other in ctx.store.artifacts(ctx.harness["id"]):
        if other["kind"] in ("consistency", "style") and not (other["kind"] == kind and other["key"] == topic):
            clash = set(ids) & set(_ids(other["content"], "rules" if other["kind"] == "consistency" else "entries"))
            problems += [f"id {i} 已用于 {other['kind']}/{other['key']}" for i in sorted(clash)]
    return problems


def consistency(ctx, content):
    problems = []
    if not check_fields(problems, content, ("topic", "title", "type", "rules"), ("empty_reason", "evidence")):
        return (content.get("topic") if isinstance(content, dict) else None), problems
    topic = topic_of(problems, content)
    if topic is None:
        return None, problems
    check_text(problems, content["title"], "title")
    kind = content["type"]
    if kind not in TYPES:
        return topic, problems + [f"type 只能是 {', '.join(TYPES)}"]
    rules = content["rules"]
    if not isinstance(rules, list):
        return topic, problems + ["rules 必须是数组"]
    reader = evidence.Reader(ctx)
    if not rules:
        check_text(problems, content.get("empty_reason"), "空 rules 的 empty_reason")
        return topic, problems + reader.check(content.get("evidence"))
    if "empty_reason" in content or "evidence" in content:
        problems.append("有 rules 时应逐条填写 evidence，不应在顶层填写 empty_reason 或 evidence")
    for i, rule in enumerate(rules):
        label = f"rules[{i}]"
        optional = ("target",) if kind == "exact_repetition" else ()
        if not check_fields(problems, rule, ("id", "status", "scope", "note", "refs", "evidence") + SPECIFIC[kind], optional,
                     f"{label} "):
            continue
        _common_fields(ctx, problems, rule, label)
        required = list(rule["refs"]) if isinstance(rule["refs"], list) else []
        if isinstance(rule.get("members"), list):
            required += [m.get("id") for m in rule["members"] if isinstance(m, dict)]
        problems += [f"{label}: {e}" for e in reader.check(rule["evidence"], required)]
        check_rule_details(ctx, problems, kind, rule, label)
    return topic, problems + _duplicate_ids(ctx, "consistency", topic, _ids(content, "rules"))


def _basis(ctx, problems, value, label):
    """Quoted meta sentences behind a translation-style entry that cites no source rows."""
    if not isinstance(value, list) or not value:
        problems.append(f"{label}: 不引原文的翻译风格条目必须引用基础资料原句 [{{doc, quote}}]，不能只凭自己的偏好")
        return
    # The base documents are files the user keeps editing: the quote is recorded, not matched.
    for i, item in enumerate(value):
        where = f"{label}[{i}]"
        if check_fields(problems, item, ("doc", "quote"), where=f"{where} "):
            check_text(problems, item["doc"], f"{where}.doc")
            check_text(problems, item["quote"], f"{where}.quote")


def style(ctx, content):
    problems = []
    if not check_fields(problems, content, ("topic", "title", "kind", "subject", "entries"), ("empty_reason", "evidence")):
        return (content.get("topic") if isinstance(content, dict) else None), problems
    topic = topic_of(problems, content)
    if topic is None:
        return None, problems
    check_text(problems, content["title"], "title")
    check_text(problems, content["subject"], "subject")
    kind = content["kind"]
    if kind not in STYLE_KINDS:
        return topic, problems + [f"kind 只能是 {', '.join(STYLE_KINDS)}"]
    entries = content["entries"]
    if not isinstance(entries, list):
        return topic, problems + ["entries 必须是数组"]
    reader = evidence.Reader(ctx)
    if not entries:
        if kind != "voice":
            problems.append("翻译风格 entries 必须是非空数组")
        check_text(problems, content.get("empty_reason"), "空 entries 的 empty_reason")
        return topic, problems + reader.check(content.get("evidence"))
    if "empty_reason" in content or "evidence" in content:
        problems.append("有 entries 时不应在顶层填写 empty_reason 或 evidence")
    general = kind == "translation"
    for i, entry in enumerate(entries):
        label = f"entries[{i}]"
        optional = ("evidence", "basis") if general else ("evidence",)
        if not check_fields(problems, entry, ("id", "status", "scope", "note", "refs"), optional, f"{label} "):
            continue
        _common_fields(ctx, problems, entry, label, refs_may_be_empty=general)
        if "basis" in entry or (general and entry["refs"] == []):
            _basis(ctx, problems, entry.get("basis"), f"{label}.basis")
        if entry["refs"] or not general or "evidence" in entry:
            refs = entry["refs"] if isinstance(entry["refs"], list) else []
            problems += [f"{label}: {e}" for e in reader.check(entry.get("evidence"), refs)]
    return topic, problems + _duplicate_ids(ctx, "style", topic, _ids(content, "entries"))
