"""Stage 6 compose: literary rewrite of the translation channels, then per-message normalization.

Plan ``rewrite:compose`` (``python cli/emt.py rewrite init``)::

    {"source_stage": "translate", "checks": {"residual": ...},
     "channels": [{"id": "argon", "sources": ["t-argon", "t-ast"], "rewrite": "<harness>", "normalize": "<harness>"}],
     "tasks": [{"id": "argon.s0001", "channel": "argon", "block": "s0001"}]}

* The **rewrite** role (``./compose.py``) reads the source channels' Chinese as prose (computed, not cached)
  and submits a free-form draft, stored once as a block text on track ``draft:<channel>``.
* The **normalize** role (``./normalize.py``) reads the Japanese and the current draft and submits one
  target per message; it is checked like a translation and stored on track ``rewrite:<channel>``.
  A ``normalize`` mark records its draft content hash; changed inputs make it inconsistent.
"""
from __future__ import annotations

from functools import cached_property
from uuid import uuid4

from emt.consistency.inputs import block_rows, memo
from emt.documents import files, guides
from emt.knowledge import view as knowledge_view
from emt.validation.translations import check_rows
from emt.errors import ToolError
from emt.database import records, translations
from emt.serialization import dumps
from emt.stages import Command, Role, Stage, common
from emt.stages.channel import glossary_lines, rule_for_rows, rule_lines
from emt.workflows import plans
from emt.database.project_lock import locked

CLASS = "normalize"


class Plan(plans.TaskPlan):
    GROUP = "channel"

    def __init__(self, store, stage):
        super().__init__(store, f"rewrite:{stage}", f"阶段 {stage} 尚未登记重写计划（python cli/emt.py rewrite init）")
        self.stage = stage
        self._draft_cache = {}
        self._mark_cache = {}

    @cached_property
    def _channels(self):
        return {c["id"]: c for c in self.data["channels"]}

    def channel(self, cid, block=None):
        return plans.channel_in_block(self._channels[cid], block)

    def task_blocks(self, task):
        return [task["block"]]

    def group(self, task):
        return self.channel(task["channel"], task["block"])

    def draft(self, cid, block):
        if cid not in self._draft_cache:
            blocks = [t["block"] for t in self.tasks(cid)]
            self._draft_cache[cid] = self.store.current_block_texts(
                f"draft:{cid}", translations.language_of(self.store), blocks)
        if block not in self._draft_cache[cid]:
            self._draft_cache[cid][block] = self.store.current_block_text(
                block, f"draft:{cid}", translations.language_of(self.store))
        return self._draft_cache[cid].get(block)

    def _normalize_mark(self, harness, block):
        if not harness:
            return None
        if harness not in self._mark_cache:
            self._mark_cache[harness] = {
                m["anchor"]: m for m in records.current_marks(self.store, CLASS, harness=harness)
                if m["anchor"].startswith("block:")}
        return self._mark_cache[harness].get(f"block:{block}")

    def state(self, task, *, verify=False):
        cid, block = task["channel"], task["block"]
        draft = self.draft(cid, block)
        if draft is None:
            return "pending"
        if verify:
            from emt.database.dependencies import stale
            if stale(self.store, f"text:{draft['id']}", 1):
                return "stale"
        mark = self._normalize_mark(self.channel(cid, block).get("normalize"), block)
        if mark is None:
            return "draft"
        if verify:
            from emt.consistency.status import stale_text_rows
            translatable = [r["id"] for r in self.store.rows(block) if r.get("translatable", True)]
            texts = records.current_texts(self.store, f"rewrite:{cid}", translatable)
            if len(texts) < len(translatable):
                return "stale"
            if stale_text_rows(self.store, block, {rid: t["id"] for rid, t in texts.items()}):
                return "stale"
        from emt.consistency.inputs import value_signature
        return "normalized" if mark["refs"].get("draft_signature") == value_signature(draft["body"]) else "stale"


def compose_sources(store, block, channels):
    """Share the same source snapshot between the readiness check, packet and input signature."""
    return memo(store, ("compose_sources", block, tuple(channels)), lambda: _compose_sources(store, block, channels))


def _compose_sources(store, block, channels):
    from emt.consistency.status import stale_text_rows
    rows = block_rows(store, block)
    ids = [row["id"] for row in rows]
    texts = {hid: records.current_texts(store, f"channel:{hid}", ids) for hid in channels}
    covered = {rid for track in texts.values() for rid in track}
    missing = [row["id"] for row in rows if row.get("translatable", True) and row["id"] not in covered]
    outdated = {}
    for hid, track in texts.items():
        heads = {rid: track[rid]["id"] for rid in ids if rid in track}
        affected = stale_text_rows(store, block, heads)
        if affected:
            outdated[hid] = affected
    return texts, {"missing": missing, "stale": outdated}


def source_problems(issues):
    problems = [f"{hid} 待复核：{'、'.join(rows)}" for hid, rows in issues["stale"].items()]
    if issues["missing"]:
        problems.append(f"缺少初翻：{'、'.join(issues['missing'])}")
    return problems


def ready_sources(store, block, channels):
    texts, issues = compose_sources(store, block, channels)
    problems = source_problems(issues)
    if problems:
        raise ToolError(f"请先处理初翻块 {block}。{'；'.join(problems)}")
    return texts


def prose(store, track, block, *, texts=None, marked=()):
    """A channel's Chinese for one block as continuous prose: ``称呼：译文`` for named speakers."""
    speakers = memo(store, "speakers", store.speakers)
    rows = block_rows(store, block)
    if texts is None:
        texts = records.current_texts(store, track, [r["id"] for r in rows])
    return plans.format_prose(speakers, [rows], lambda r: texts[r["id"]]["body"] if r["id"] in texts else None,
                              marked=marked)


def local_section(data):
    decisions = data.get("local_decisions")
    if not decisions:
        return []
    lines = ["# 本块用户裁定（仅限所列位置，标注不写入正文）"]
    for item in decisions:
        lines.append(("、".join(item["rows"]) or "本块") + "：" + item["resolution"])
    return ["\n".join(lines)]


# ---- rewrite role --------------------------------------------------------------

def plan_of(ctx):
    return Plan(ctx.store, ctx.stage.name)


def status(ctx, args):
    plan = plan_of(ctx)
    tasks = plan.assigned(ctx.harness["id"], ctx.stage.role)
    channels = sorted({t["channel"] for t in tasks})
    return {"channel": tasks[0]["channel"] if tasks else None, "channels": channels,
            "tasks": [{**t, "state": plan.state(t, verify=args.verify)} for t in tasks]}


def status_args(parser):
    parser.add_argument("--verify", action="store_true", help="逐项核对稿件和上游输入的一致性")


def world(ctx, args):
    task, _ = plan_of(ctx).assignment(args.task, ctx.harness["id"], ctx.stage.role)
    block = task["block"]
    view = knowledge_view.View(ctx.store, set(common.horizon(ctx, block)))
    return {"at": block, "world": [{"name": n, **d} for n, d in view.entries("world").items()]}


def world_text(data):
    entries = [f"## {entry['title']} [{entry['name']}]\n\n{entry['body']}" for entry in data["world"]]
    return "\n\n".join([f"# 共享设定 · {data['at']}", *(entries or ["（本块没有可查阅的设定）"])])


def compose_packet(ctx, args):
    plan = plan_of(ctx)
    task, channel = plan.assignment(args.task, ctx.harness["id"], "rewrite")
    block = task["block"]
    texts = ready_sources(ctx.store, block, channel["sources"])
    view = knowledge_view.View(ctx.store, set(common.horizon(ctx, block)))
    rows = block_rows(ctx.store, block)
    speakers = memo(ctx.store, "speakers", ctx.store.speakers)
    # Keep matches inside translated messages, including terms containing spaces.
    source = "\0".join(r["text"] for r in rows if r.get("translatable", True))
    draft = plan.draft(channel["id"], block)
    from emt.consistency.inputs import input_signature
    language = translations.language_of(ctx.store)
    decisions = records.local_decisions(ctx.store, block)
    marked = {rid for item in decisions for rid in item["rows"]}
    sources = [{"channel": s, "text": prose(ctx.store, f"channel:{s}", block, texts=texts[s], marked=marked)}
               for s in channel["sources"]]
    return {"task": task["id"], "block": block,
            "input_signature":input_signature(ctx.store,"compose",dumps({"stage":ctx.stage.name,"channel":channel["id"],"block":block})),
            "tags": guides.focus(ctx.store, block), "briefing": guides.for_context(ctx, block),
            "names": [t for t in view.terms().values()
                      if t.get("language", language) == language and t["source"] in source],
            "speakers": sorted({common.speaker_name(speakers, r) for r in rows}),
            "sources": sources, "current_draft": draft["body"] if draft else None,
            "local_decisions": decisions,
            "output": f"draft/{task['id']}.txt"}


def compose_packet_text(data):
    sections = [
        f"# 重写任务 {data['task']}（剧情块 {data['block']}）",
        "# 翻译指导（briefing）\n\n" + common.brief_text(data),
        "# 用语\n\n" + ("\n".join(glossary_lines(data["names"])) or "（无）"),
        "说话人：" + ("、".join(data["speakers"]) or "（无）"),
    ]
    sections += local_section(data)
    sections += [f"## 初翻来源 · {source['channel']}\n\n{source['text'] or '（无译文）'}" for source in data["sources"]]
    if data["current_draft"] is not None:
        sections.append("# 上次重写稿\n\n" + data["current_draft"])
    sections.append(f"交稿文件：{data['output']}\n输入摘要：{data['input_signature']}")
    return "\n\n".join(sections)


def compose_submit(ctx, args):
    with locked(ctx.store.path):
        return _compose_submit(ctx, args)


def _compose_submit(ctx, args):
    plan = plan_of(ctx)
    task, channel = plan.assignment(args.task, ctx.harness["id"], "rewrite")
    from emt.consistency.inputs import input_signature
    ready_sources(ctx.store, task["block"], channel["sources"])
    key = dumps({"stage": ctx.stage.name, "channel": channel["id"], "block": task["block"]})
    if not getattr(args, "expected_inputs", None) or input_signature(ctx.store, "compose", key) != args.expected_inputs:
        raise ToolError("重写输入已变化或缺少摘要，请重新取 packet 并用 --expected-inputs 回传输入摘要")
    body = common.read_text_submission(ctx, args.file)
    if not body.strip():
        return {"accepted": False, "task": task["id"], "problems": ["重写稿为空"]}, 1
    tid = records.put_block_text(ctx.store, ctx.stage.name, ctx.harness["id"], f"draft:{channel['id']}", task["block"],
                                 body, ctx.actor, inputs=[{"kind": "compose", "key": key}])
    return {"accepted": True, "task": task["id"], "draft": tid}


# ---- normalize role --------------------------------------------------------------

def normalize_material(ctx, task, channel, draft, rows):
    block = task["block"]
    view = knowledge_view.View(ctx.store, set(common.horizon(ctx, block)))
    speakers = memo(ctx.store, "speakers", ctx.store.speakers)
    from emt.consistency.inputs import effective, prefetch_sources, source_signature, value_signature
    language = translations.language_of(ctx.store)
    hid = ctx.harness["id"]
    prefetch_sources(ctx.store, [r["id"] for r in rows])
    selected = {r["id"]: effective(ctx.store, r["id"], language, ctx.stage.name, hid)
                for r in rows if r.get("translatable", True)}
    chosen = {part: {k for value in selected.values() for k in value[part]} for part in ("terms", "rules")}
    data = {"task": task["id"], "block": block,
            "binding_policy": "ignore" if guides.binding_ignored(ctx.store, block) else "enforce",
            "source": [{"id": r["id"], "type": r["type"], "speaker": common.speaker_name(speakers, r),
                        **({"continuation_of": r["continuation_of"]} if r.get("continuation_of") else {}),
                        "text": r["text"], **({"segments": r["segments"], "speaker_id": r["speaker_id"]} if r.get("segments") else {}),
                        "translatable": r.get("translatable", True)} for r in rows],
            "synopsis": (view.synopsis(block) or {}).get("summary"),
            "glossary": [t for k, t in view.terms().items() if k in chosen["terms"]],
            "rules": [rule_for_rows(r, k, selected) for k, r in view.entries("rule").items() if k in chosen["rules"]],
            "briefing": guides.for_context(ctx, block),
            "draft": draft["body"]}
    if decisions := records.local_decisions(ctx.store, block):
        data["local_decisions"] = decisions
    signatures = {rid: {"source_signature": source_signature(ctx.store, rid), "input_signature": value_signature(inputs)}
                  for rid, inputs in selected.items()}
    targets = records.current_texts(ctx.store, f"rewrite:{channel['id']}", selected)
    # Keep the published baseline so a retry cannot overwrite a newer normalization.
    snapshot = {"task": task["id"], "block": block, "channel": channel["id"],
                "material": value_signature(data), "rows": signatures,
                "targets": {rid: record["body"] for rid, record in targets.items()}}
    return data, snapshot


def normalize_assignment(ctx, task_id):
    plan = plan_of(ctx)
    task, channel = plan.assignment(task_id, ctx.harness["id"], "normalize")
    draft = plan.draft(channel["id"], task["block"])
    if draft is None:
        raise ToolError(f"任务 {task['id']} 还没有重写稿")
    return plan, task, channel, draft


def normalize_receipt(ctx, name):
    return ctx.store.path.parent / "normalize-dispatch" / ctx.harness["id"] / name


def normalize_packet(ctx, args):
    with locked(ctx.store.path):
        _, task, channel, draft = normalize_assignment(ctx, args.task)
        data, snapshot = normalize_material(ctx, task, channel, draft, block_rows(ctx.store, task["block"]))
        name = f"{uuid4().hex}.json"
        files.write_json(normalize_receipt(ctx, name), snapshot)
    (ctx.dir / "novel").mkdir(exist_ok=True)
    return {**data, "output": f"novel/{name}"}


def source_row_text(row):
    lines = [f"### 原文消息 {row['id']} | {row['type']} | {row['speaker']}"]
    if row.get("continuation_of"):
        lines.append(f"[续接 {row['continuation_of']}]")
    if not row["translatable"]:
        lines.append("（仅作上下文）")
    return "\n".join([*lines, "", common.annotated_text(row)])


def normalize_packet_text(data):
    binding = "允许偏离定文" if data["binding_policy"] == "ignore" else "落实适用的定文"
    sections = [
        f"# 规范化任务 {data['task']}（剧情块 {data['block']}）",
        f"定文要求：{binding}",
        "# 翻译指导（briefing）\n\n" + common.brief_text(data),
        "# 剧情梗概\n\n" + (data["synopsis"] or "（无）"),
        *local_section(data),
        "# 用语\n\n" + ("\n".join(glossary_lines(data["glossary"])) or "（无）"),
        "# 适用规则\n\n" + ("\n\n".join("\n".join(rule_lines(rule)) for rule in data["rules"]) or "（无）"),
        "# 逐条日文原文\n\n" + ("\n\n".join(map(source_row_text, data["source"])) or "（无）"),
        "# 重写稿\n\n" + data["draft"],
    ]
    task, output = data["task"], data["output"]
    sections.append(f"交稿文件：{output}\n"
                    '按原文行 ID 返回每个可译行的译文：{"rows":[{"id":"…","target":"…"}]}\n'
                    f"交稿命令：python ./normalize.py submit {task} {output}")
    return "\n\n".join(sections)


def normalize_submit(ctx, args):
    with locked(ctx.store.path):
        return _normalize_submit(ctx, args)


def _normalize_submit(ctx, args):
    plan, task, channel, draft = normalize_assignment(ctx, args.task)
    path = common.submission_path(ctx, args.file)
    data = common.read_submission(ctx, args.file)
    if not isinstance(data, dict) or set(data) != {"rows"} or not isinstance(data["rows"], list):
        raise ToolError('规范化稿需要 {"rows":[{"id":"…","target":"…"}]}')
    items = data["rows"]
    if any(not isinstance(r, dict) or not isinstance(r.get("id"), str) for r in items):
        raise ToolError("每条译文须有字符串 id")
    rows = block_rows(ctx.store, task["block"])
    translatable = [r for r in rows if r.get("translatable", True)]
    snapshot = files.read_json(normalize_receipt(ctx, path.name)) if path.parent == ctx.dir / "novel" else None
    if snapshot is None:
        raise ToolError("没有找到本次派发记录，请使用 packet 给出的交稿文件")
    if snapshot["task"] != task["id"]:
        raise ToolError("交稿文件与本任务不符，请使用 packet 给出的文件")
    if any(set(r) - {"id", "target"} for r in items):
        raise ToolError("每条译文只填写 id 和 target，请按本次 packet 的格式交稿")
    _, current = normalize_material(ctx, task, channel, draft, rows)
    replaced = any(current["targets"].get(r["id"]) not in (snapshot["targets"].get(r["id"]), r.get("target"))
                   for r in items)
    if (current["channel"] != snapshot["channel"] or current["material"] != snapshot["material"]
            or current["rows"] != snapshot["rows"] or replaced):
        raise ToolError(f"本次材料已更新，请重新读取 packet {task['id']} 后核对译稿")
    items = [{**r, **snapshot["rows"].get(r["id"], {})} for r in items]
    problems, signals = check_rows(ctx.store, translatable, items, (plan.data.get("checks") or {}).get("residual"),
                                         guides.binding_ignored(ctx.store, task["block"]), notes=False, require_source=True)
    if problems:
        return {"accepted": False, "task": task["id"], "problems": problems}, 1
    with ctx.store.tx(ctx.actor, "text.put", f"rewrite:{channel['id']}", {"rows": len(items), "stage": ctx.stage.name}):
        changed = records.put_texts(ctx.store, f"rewrite:{channel['id']}", ctx.stage.name, ctx.harness["id"],
                                    [{"row": r["id"], "body": r["target"],
                                      **{k: r[k] for k in ("source_signature", "input_signature") if k in r}} for r in items], ctx.actor)
        anchors = [f"row:{r['id']}" for r in translatable]
        records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"],
                          [{"anchor": f"row:{s['row']}", "level": "yellow", "reason": s["reason"]} for s in signals],
                          "check", anchors, ctx.actor)
        records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"],
                          [{"anchor": f"block:{task['block']}", "level": "green", "reason": "规范化通过",
                            "refs": {"draft": draft["id"]}}], CLASS, [f"block:{task['block']}"], ctx.actor)
    return {"accepted": True, "task": task["id"], "changed": len(changed), "signals": signals}


def roles():
    status_cmd = Command("查看当前交稿状态，可选 --verify 检查输入一致性", status, status_args, plans.status_text("block"))
    task_args, result_text = plans.task_args, plans.result_text
    world_cmd = Command("按需查阅本任务剧情视野内的共享设定", world, task_args, world_text)
    roles = {
        "rewrite": Role("compose", "重写", {
            "status": status_cmd,
            "brief": common.COMMANDS["brief"],
            "world": world_cmd,
            "packet": Command("一个任务的输入：各来源中文（小说形式）、翻译指导、用语、当前稿",
                              compose_packet, task_args, compose_packet_text),
            "submit": Command("提交重写稿（本目录内的 UTF-8 文本）", compose_submit,
                              lambda p: plans.submit_args(p, "重写 packet 末尾的输入摘要"), result_text)}),
        "normalize": Role("normalize", "规范化", {
            "status": status_cmd,
            "brief": common.COMMANDS["brief"],
            "world": world_cmd,
            "packet": Command("一个任务的输入：逐条日文原文、重写稿全文、用语、规则、翻译指导",
                              normalize_packet, task_args, normalize_packet_text),
            "submit": Command("提交 packet 指定的逐条译文文件",
                              normalize_submit, plans.submit_args, result_text)}),
    }
    return roles


STAGE = Stage(number=6, name="compose", command="compose", title="重写与规范化", commands={}, roles=roles())
