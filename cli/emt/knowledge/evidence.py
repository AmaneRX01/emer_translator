"""Search evidence: a harness saves the *query* it read through; checks replay it against the store.

Nothing from the source is copied: the saved record is ``{text, at, type, speaker, regex, total}``.
Replay at check time gives the rows the evidence covers, so a re-imported source is judged as it is now.
"""
from __future__ import annotations

import re

from emt.errors import ToolError
from emt.paths import KEY
from emt.validation.source import TYPES

MAX_ROWS = 300
KIND = "evidence"


def query_problems(query):
    problems = []
    text = query.get("text")
    if not isinstance(text, str) or not text.strip():
        problems.append("搜索关键词不能为空")
    if query.get("type") is not None and query["type"] not in TYPES:
        problems.append("--type 不是原文消息类型")
    if query.get("regex") and isinstance(text, str) and text.strip():
        try:
            if re.compile(text).search("") is not None:
                problems.append("搜索正则会匹配空串（如 .* 或 a?），等于全作导出；写出要找的词")
        except re.error as exc:
            problems.append(f"搜索正则无效: {exc}")
    return problems


def run(ctx, query, limit=None, offset=0):
    from emt.stages.common import horizon
    blocks = horizon(ctx, query["at"]) if query.get("at") else None
    scope = ctx.harness.get("data", {}).get("scope")
    if scope is not None:
        scope = set(scope)
        blocks = [b for b in (blocks if blocks is not None else scope) if b in scope]
    return ctx.store.search(query["text"], blocks=blocks, limit=limit, offset=offset, regex=bool(query.get("regex")),
                            type=query.get("type"), speaker=query.get("speaker"), originals=ctx.stage.originals_only)


def save(ctx, name, query):
    """Run and store one query as this harness's evidence ``name``; refuses over-broad queries."""
    if not isinstance(name, str) or not KEY.fullmatch(name):
        raise ToolError("证据名不能为空，不能含空白或 / \\ : #")
    problems = query_problems(query)
    if problems:
        raise ToolError("；".join(problems))
    hits = run(ctx, query, limit=MAX_ROWS + 1)
    if len(hits) > MAX_ROWS:
        raise ToolError(f"超过单份搜索证据上限 {MAX_ROWS} 行，请换更具体的词或用 --type、--speaker、--at 缩小范围")
    if not hits:
        raise ToolError("没有命中，不能保存为证据")
    record = {**query, "total": len(hits)}
    version = ctx.store.submit(ctx.harness["id"], ctx.stage.name, KIND, name, record, actor=ctx.actor)
    return hits, version


class Reader:
    """Replays this harness's saved evidence once per check run."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.cache = {}

    def covered(self, name):
        if name not in self.cache:
            saved = self.ctx.store.artifact(self.ctx.harness["id"], KIND, name) if isinstance(name, str) else None
            if saved is None:
                self.cache[name] = (set(), [f"没有名为 {name!r} 的搜索证据；先用 search … --save <名字> 保存"])
            else:
                hits = run(self.ctx, saved["content"])
                problems = []
                if len(hits) > MAX_ROWS:
                    problems.append(f"{name}: 按当前原文重放命中 {len(hits)} 行，超过上限 {MAX_ROWS}；重新检索并校对")
                elif len(hits) != saved["content"]["total"]:
                    problems.append(f"{name}: 按当前原文重放命中 {len(hits)} 行，保存时为 {saved['content']['total']} 行；"
                                    "原文已变化，重新检索并校对")
                self.cache[name] = ({h["id"] for h in hits}, problems)
        return self.cache[name]

    def check(self, value, required_refs=()):
        """Problems with one ``evidence: {searches, review}`` field covering ``required_refs``."""
        if not isinstance(value, dict) or set(value) != {"searches", "review"}:
            return ["evidence 必须是 {searches: [证据名], review: 逐处校对说明}"]
        problems = []
        if not isinstance(value["review"], str) or not value["review"].strip():
            problems.append("evidence.review 必须说明逐处原文校对及关系判断，不能只凭印象")
        if not isinstance(value["searches"], list) or not value["searches"]:
            return problems + ["evidence.searches 必须引用至少一份本 harness 保存的搜索证据"]
        found = set()
        for name in value["searches"]:
            ids, errors = self.covered(name)
            problems.extend(errors)
            found.update(ids)
        missing = sorted({r for r in required_refs if isinstance(r, str)} - found)
        if missing:
            problems.append(f"原文引用或关联片段未被所引搜索证据覆盖: {', '.join(missing)}")
        return problems
