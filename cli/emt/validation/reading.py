"""Stage 2 reading: read the work block by block, one summary per block, then a private world.

Submissions: ``reading`` keyed by block, ``world`` keyed by topic. Both stay this harness's own;
stage 4 gathers them by querying the store.
"""
from __future__ import annotations

from emt.stages import common
from emt.validation.common import check_fields, check_refs, rows_text, topic_of, visible_chars

SUMMARY_MAX_CHARS = 300
FINDING_KINDS = ("question", "term", "voice", "foreshadowing", "reveal", "other")
STATUSES = ("observed", "inferred", "unknown")


def summary_problems(ctx, block, summary, refs, seen):
    """A block summary: non-empty, within the length limit, citing rows in sight and at least one of the block."""
    problems = []
    if not isinstance(summary, str) or not summary.strip():
        problems.append("summary 必须是非空字符串")
    elif visible_chars(summary) > SUMMARY_MAX_CHARS:
        problems.append(f"summary 有 {visible_chars(summary)} 个非空白字符，超过上限 {SUMMARY_MAX_CHARS}")
    located = check_refs(ctx, problems, refs, "", seen)
    if located and block not in located.values():
        problems.append(f"refs 至少要有一条属于本块 {block}")
    return problems


def reading(ctx, content):
    problems = []
    if not check_fields(problems, content, ("block", "summary", "refs", "findings")):
        return (content.get("block") if isinstance(content, dict) else None), problems
    bid = content["block"]
    block = ctx.store.block(bid) if isinstance(bid, str) else None
    if block is None:
        return None, problems + [f"block 不是已有剧情块: {bid!r}"]
    if block.get("edition"):
        return None, problems + [f"{bid} 是改写版本的新块，由第四阶段统筹自写梗概，不需要阅读梗概"]
    seen = set(common.horizon(ctx, bid))
    problems += summary_problems(ctx, bid, content["summary"], content["refs"], seen)
    findings = content["findings"]
    if not isinstance(findings, list):
        problems.append("findings 必须是数组（可以为空）")
        findings = []
    for i, f in enumerate(findings):
        where = f"findings[{i}] "
        if not check_fields(problems, f, ("kind", "status", "note", "refs"), ("quote",), where):
            continue
        if f["kind"] not in FINDING_KINDS:
            problems.append(f"{where}kind 只能是 {', '.join(FINDING_KINDS)}")
        if f["status"] not in STATUSES:
            problems.append(f"{where}status 只能是 {', '.join(STATUSES)}")
        if not isinstance(f["note"], str) or not f["note"].strip():
            problems.append(f"{where}note 必须是非空字符串")
        cited = check_refs(ctx, problems, f["refs"], where, seen)
        if "quote" in f:
            texts = rows_text(ctx, cited).values()
            if not isinstance(f["quote"], str) or not f["quote"] or not any(f["quote"] in t for t in texts):
                problems.append(f"{where}quote 必须是所引某一行原文的片段")
    return bid, problems


def world(ctx, content):
    problems = []
    if not check_fields(problems, content, ("topic", "title", "entries")):
        return (content.get("topic") if isinstance(content, dict) else None), problems
    topic = topic_of(problems, content)
    if topic is None:
        return None, problems
    if not isinstance(content["title"], str) or not content["title"].strip():
        problems.append("title 必须是非空字符串")
    entries = content["entries"]
    if not isinstance(entries, list) or not entries:
        return topic, problems + ["entries 必须是非空数组"]
    for i, e in enumerate(entries):
        where = f"entries[{i}] "
        if not check_fields(problems, e, ("status", "note", "refs"), where=where):
            continue
        if e["status"] not in STATUSES:
            problems.append(f"{where}status 只能是 {', '.join(STATUSES)}")
        if not isinstance(e["note"], str) or not e["note"].strip():
            problems.append(f"{where}note 必须是非空字符串")
        check_refs(ctx, problems, e["refs"], where)
    return topic, problems


