"""Stage 8 adapt: rewrite the original source into a new edition in the same language, then cut it into messages.

Plan ``adapt:adapt`` (``python cli/emt.py adapt init``)::

    {"editions": [{"id": "kids", "rewrite": "<harness>", "normalize": "<harness>"}],
     "tasks": [{"id": "kids.s0001", "edition": "kids", "blocks": ["s0001"]}]}

* The **rewrite** role (``./adapt.py``) reads the task's original blocks as prose and submits a free-form
  draft in the source language, stored once as a block text on track ``adapt:<edition>``.
* The **normalize** role (``./adapt-normalize.py``) cuts the current draft into blocks of messages. They are
  applied as source changes: new blocks carry ``edition`` and ``derived_from`` (the original blocks), rows may
  carry ``derived_from`` (original rows). Edition blocks link to each other along the original story DAG
  and are translated like any block, reusing their originals' tags and scoped knowledge; each needs its own
  synopsis. Blocks left over when a plan changes or an original is excluded are orphans (``adapt prune``).
"""
from __future__ import annotations

from collections import defaultdict
from functools import cached_property
import re

from emt.documents import guides
from emt.errors import Conflict, ToolError
from emt.database import records, source_delta, translations
from emt.database.project_lock import locked
from emt.serialization import dumps
from emt.stages import Command, Role, Stage, common
from emt.validation.common import check_fields, strings
from emt.validation.source import TYPES, Source
from emt.workflows import plans

ROW_FIELDS = {"type", "speaker_id", "speaker_name", "text", "translatable", "derived_from", "segments"}
ROW_REQUIRED = ("type", "speaker_id", "text")
EDITION_BASE = 10 ** 12  # edition block orders: base x (edition index + 1) + position; orphans after the editions


def source_language(store):
    from emt.documents.files import project
    return translations.language_of(store, project(store).get("source_language", "ja"))


def _produced_by(block):
    """The (edition, original blocks) key of an edition block, matching its task's."""
    return block["edition"], tuple(block.get("derived_from") or [])


class Plan(plans.TaskPlan):
    """The adapt plan, read for one operation: active blocks are loaded once."""
    GROUP = "edition"

    def __init__(self, store):
        super().__init__(store, "adapt:adapt", "尚未登记改写计划（python cli/emt.py adapt init）")
        self._draft_cache = {}
        self._mark_cache = {}

    @cached_property
    def _editions(self):
        return {e["id"]: e for e in self.data["editions"]}

    def edition(self, eid):
        return self._editions[eid]

    def task_blocks(self, task):
        return task["blocks"]

    def group(self, task):
        return self.edition(task["edition"])

    @cached_property
    def originals(self):
        """Active original blocks, in play order."""
        return [b for b in self.blocks if not b.get("edition")]

    @cached_property
    def edition_blocks(self):
        """Every active edition block, in play order."""
        return [b for b in self.blocks if b.get("edition")]

    @cached_property
    def _produced(self):
        produced = defaultdict(list)
        for b in self.edition_blocks:
            produced[_produced_by(b)].append(b)
        return produced

    def draft(self, task):
        """The current draft written from exactly this task's ordered blocks; one written for another block list
        does not count."""
        eid, first = task["edition"], task["blocks"][0]
        if eid not in self._draft_cache:
            firsts = [t["blocks"][0] for t in self.tasks(eid)]
            self._draft_cache[eid] = self.store.current_block_texts(
                f"adapt:{eid}", source_language(self.store), firsts)
        draft = self._draft_cache[eid].get(first)
        if not draft:
            return None
        if draft["note"] != dumps(task["blocks"]) or draft_blocks(self.store, draft["id"]) != set(task["blocks"]):
            return None
        return draft

    def outputs(self, task):
        """The edition blocks this task produced, in order."""
        return self._produced.get((task["edition"], tuple(task["blocks"])), [])

    def orphans(self):
        """Edition blocks no current task produces: the plan changed, or an original block was excluded."""
        current = {(t["edition"], tuple(t["blocks"])) for t in self.tasks()}
        return [b for b in self.edition_blocks if _produced_by(b) not in current]

    def _mark(self, edition, first_block):
        if edition not in self._mark_cache:
            marks = {}
            for m in records.current_marks(self.store, mark_class(edition)):
                marks[m["anchor"]] = m
            self._mark_cache[edition] = marks
        return self._mark_cache[edition].get(f"block:{first_block}")

    def state(self, task):
        """pending: no draft; stale: the originals changed since the draft (rewrite again); draft: the current
        draft is not normalized yet; normalized: the edition blocks follow the current draft."""
        draft = self.draft(task)
        if draft is None:
            return "pending"
        from emt.database.dependencies import stale
        if stale(self.store, f"text:{draft['id']}", 1):
            return "stale"
        mark = self._mark(task["edition"], task["blocks"][0])
        if mark is None or mark["refs"].get("blocks") != task["blocks"] or not self.outputs(task):
            return "draft"
        from emt.consistency.inputs import value_signature
        return "normalized" if mark["refs"].get("draft_signature") == value_signature(draft["body"]) else "draft"

    def report(self):
        """The whole plan's progress, JSON-friendly (``adapt status``; ``adapt check`` passes on ``complete``)::

            {"tasks": [{"id", "edition", "blocks", "state", "outputs": [edition block ids]}],  # active tasks
             "orphans": [{"id", "edition", "title", "derived_from"}],  # edition blocks no active task produces
             "dropped": [ids of tasks whose original blocks are not all active],
             "pending": ["<task>: <state>", "孤立的改写块 <block>（adapt prune 排除）"],
             "complete": true when nothing is pending}"""
        tasks = [{**t, "state": self.state(t), "outputs": [b["id"] for b in self.outputs(t)]} for t in self.tasks()]
        current = {t["id"] for t in tasks}
        orphans = [{"id": b["id"], "edition": b["edition"], "title": b.get("title"), "derived_from": b.get("derived_from") or []}
                   for b in self.orphans()]
        pending = [f"{t['id']}: {t['state']}" for t in tasks if t["state"] != "normalized"]
        pending += [f"孤立的改写块 {b['id']}（adapt prune 排除）" for b in orphans]
        return {"tasks": tasks, "orphans": orphans, "dropped": [t["id"] for t in self.data["tasks"] if t["id"] not in current],
                "pending": pending, "complete": not pending}


def mark_class(edition):
    return f"adapt:{edition}"


def draft_blocks(store, tid):
    """The original blocks a draft was written from (its recorded block inputs)."""
    return {r[0] for r in store.conn.execute(
        "SELECT key FROM dependency WHERE owner=? AND revision='1' AND kind='block'", (f"text:{tid}",))}


def put_draft(store, stage, harness, task, body, actor):
    """Make ``body`` the task's current draft with every block of the task as an input; an unchanged draft of the
    same ordered blocks adds nothing."""
    return records.put_block_text(store, stage, harness, f"adapt:{task['edition']}", task["blocks"][0], body, actor,
                                  language=source_language(store),
                                  inputs=[{"kind": "block", "key": b} for b in task["blocks"][1:]],
                                  note=dumps(task["blocks"]))


def prose(speakers, blocks):
    """Original rows (one list per block) as continuous prose: ``称呼：正文`` for named speakers."""
    return plans.format_prose(speakers, blocks, lambda r: r["text"])


def _task_tags(store, blocks):
    found = {}
    for b in blocks:
        for t in guides.focus(store, b):
            found.setdefault(t["tag"], {"tag": t["tag"], "label": t["label"], "kind": t["kind"]})
    return [found[t] for t in sorted(found)]


def _task_briefing(ctx, task):
    seen, out = set(), []
    for b in task["blocks"]:
        for item in guides.for_context(ctx, b, edition=task["edition"]):
            if item["guide"] not in seen:
                seen.add(item["guide"])
                out.append(item)
    return out


def brief_args(parser):
    common.brief_args(parser)
    parser.add_argument("--edition", help="本角色负责的版本，省略只看通用指导")


def brief(ctx, args):
    if not args.edition:
        return common.brief(ctx, args)
    tasks = Plan(ctx.store).assigned(ctx.harness["id"], ctx.stage.role)
    if not any(t["edition"] == args.edition and (not args.block or args.block in t["blocks"]) for t in tasks):
        raise ToolError("本目录没有对应的改写任务")
    return {"block": args.block, "tags": guides.focus(ctx.store, args.block) if args.block else [],
            "briefing": guides.for_context(ctx, args.block, edition=args.edition)}


def input_signature(store, task):
    from emt.consistency.inputs import input_signature as signature, value_signature
    return value_signature([signature(store, "block", b) for b in task["blocks"]])


# ---- rewrite role ----------------------------------------------------------------

def status(ctx, args):
    plan = Plan(ctx.store)
    tasks = plan.assigned(ctx.harness["id"], ctx.stage.role)
    return {"editions": sorted({t["edition"] for t in tasks}), "tasks": [{**t, "state": plan.state(t)} for t in tasks]}


def rewrite_packet(ctx, args):
    plan = Plan(ctx.store)
    task, edition = plan.assignment(args.task, ctx.harness["id"], "rewrite")
    speakers = ctx.store.speakers()
    rows = [ctx.store.rows(b) for b in task["blocks"]]
    draft = plan.draft(task)
    return {"task": task["id"], "blocks": task["blocks"], "edition": edition["id"],
            "input_signature": input_signature(ctx.store, task),
            "source": prose(speakers, rows),
            "tags": _task_tags(ctx.store, task["blocks"]), "briefing": _task_briefing(ctx, task),
            "speakers": sorted({common.speaker_name(speakers, r) for block in rows for r in block}),
            "current_draft": draft["body"] if draft else None,
            "output": f"draft/{task['id']}.txt"}


def rewrite_packet_text(data):
    sections = [f"# 改写任务 {data['task']}（版本 {data['edition']}，原作块 {' '.join(data['blocks'])}）",
                "# 翻译指导（briefing）\n\n" + common.brief_text(data),
                "说话人：" + ("、".join(data["speakers"]) or "（无）"),
                "# 原作原文\n\n" + (data["source"] or "（无）")]
    if data["current_draft"] is not None:
        sections.append("# 当前改写稿\n\n" + data["current_draft"])
    sections.append(f"交稿文件：{data['output']}（UTF-8 文本）\n"
                    f"交稿命令：python ./adapt.py submit {data['task']} {data['output']} "
                    f"--expected-inputs {data['input_signature']}")
    return "\n\n".join(sections)


def rewrite_submit(ctx, args):
    body = common.read_text_submission(ctx, args.file)
    with locked(ctx.store.path):
        plan = Plan(ctx.store)
        task, edition = plan.assignment(args.task, ctx.harness["id"], "rewrite")
        if not getattr(args, "expected_inputs", None) or args.expected_inputs != input_signature(ctx.store, task):
            raise ToolError("原文已变化或缺少摘要，请传 --expected-inputs packet.input_signature")
        if not body.strip():
            return {"accepted": False, "task": task["id"], "problems": ["改写稿为空"]}, 1
        tid = put_draft(ctx.store, ctx.stage.name, ctx.harness["id"], task, body, ctx.actor)
    return {"accepted": True, "task": task["id"], "draft": tid}


# ---- normalize role --------------------------------------------------------------

def normalize_packet_text(data):
    def row_line(r):
        return common.format_row({**r, "speaker_name": r.get("speaker") or r.get("speaker_name") or "-"})
    sections = [f"# 整理任务 {data['task']}（版本 {data['edition']}，原作块 {' '.join(data['blocks'])}）",
                "# 翻译指导（briefing）\n\n" + common.brief_text({"briefing": data["briefing"]}),
                "# 改写稿\n\n" + data["draft"]]
    for block in data["original"]:
        sections.append(f"# 原作逐条原文 · {block['block']}\n" + "\n".join(map(row_line, block["rows"])))
    for block in data["current"]:
        rows = [row_line(r) for r in block["rows"]]
        sections.append(f"# 现有新块 {block['id']} {block.get('title') or ''}\n" + "\n".join(rows))
    sections.append("说话人：" + "、".join(f"{s['id']} {s['name'] or '（无名）'}" for s in data["speakers"]))
    sections.append("消息类型：" + "、".join(data["types"]))
    sections.append(f"交稿文件：{data['output']}\n"
                    '交稿格式：{"blocks":[{"title"?,"rows":[{"type","speaker_id","text","derived_from"?}]}]}\n'
                    f"交稿命令：python ./adapt-normalize.py submit {data['task']} {data['output']} "
                    f"--expected-inputs {data['input_signature']}")
    return "\n\n".join(sections)


def normalize_packet(ctx, args):
    plan = Plan(ctx.store)
    task, edition = plan.assignment(args.task, ctx.harness["id"], "normalize")
    draft = plan.draft(task)
    if draft is None:
        raise ToolError(f"任务 {task['id']} 还没有改写稿")
    speakers = ctx.store.speakers()
    from emt.consistency.inputs import value_signature
    return {"task": task["id"], "blocks": task["blocks"], "edition": edition["id"],
            "input_signature": value_signature(draft["body"]), "draft": draft["body"],
            "original": [{"block": b, "rows": [{"id": r["id"], "type": r["type"], "speaker_id": r.get("speaker_id"),
                                                "speaker": common.speaker_name(speakers, r), "text": r["text"],
                                                **({"segments": r["segments"]} if r.get("segments") else {})}
                                               for r in ctx.store.rows(b)]} for b in task["blocks"]],
            "speakers": [{"id": sid, "name": data.get("name")} for sid, data in speakers.items()],
            "current": [{"id": b["id"], "title": b.get("title"), "rows": ctx.store.rows(b["id"])} for b in plan.outputs(task)],
            "types": sorted(TYPES),
            "briefing": _task_briefing(ctx, task),
            "output": f"edition/{task['id']}.json"}


def _check_blocks(store, task, data):
    """The submission's shape and what only an edition requires (rows map into this task's originals, a
    translatable message has text); every row also gets the source row checks, named by its place."""
    if not isinstance(data, dict) or set(data) != {"blocks"} or not isinstance(data["blocks"], list) or not data["blocks"]:
        return ['整理文件必须是 {"blocks": [{"title"?, "rows": [...]}]}，至少一块']
    allowed = {r["id"] for b in task["blocks"] for r in store.rows(b)}
    problems, places = [], {}
    for i, block in enumerate(data["blocks"], 1):
        where = f"第 {i} 块"
        if not isinstance(block, dict) or set(block) - {"title", "rows"} or not isinstance(block.get("rows"), list) or not block["rows"]:
            problems.append(f"{where}: 只能有 title 与非空的 rows")
            continue
        if block.get("title") is not None and not isinstance(block["title"], str):
            problems.append(f"{where}: title 必须是字符串或 null")
        for j, row in enumerate(block["rows"], 1):
            at = f"{where}第 {j} 行"
            if not check_fields(problems, row, ROW_REQUIRED, ROW_FIELDS, f"{at}: "):
                continue
            if not isinstance(row["type"], str) or row["speaker_id"] is not None and not isinstance(row["speaker_id"], str):
                problems.append(f"{at}: type 必须是字符串，speaker_id 必须是字符串或 null")
                continue
            if row.get("translatable", True) is True and isinstance(row["text"], str) and not row["text"].strip():
                problems.append(f"{at}: 可译消息的 text 不能为空")
            if strings(row.get("derived_from")) and not set(row["derived_from"]) <= allowed:
                problems.append(f"{at}: derived_from 只能列本任务原作块中的行 ID")
            places[f"#{len(places)}"] = (at, row)
    return problems + _source_problems(store, task, places)


def _source_problems(store, task, places):
    """The source row checks (validation/source.py) on submitted rows {placeholder id: (place, row)}."""
    errors = Source.validate_rows({"edition": {"derived_from": task["blocks"]}},
                                  {"edition": [{**row, "id": rid} for rid, (_, row) in places.items()]},
                                  store.speakers(), strict=False)
    return [re.sub(r"^rows/edition\.jsonl (#\d+)", lambda m: places[m[1]][0], e) for e in errors]


def _ids(store, base, count, keep):
    """``keep`` reused ids first, then fresh ids ``base``, ``base.2``, ... never used before."""
    pattern = f"{base}.%"
    taken = {r[0] for r in store.conn.execute(
        "SELECT id FROM block WHERE id=? OR id LIKE ? UNION SELECT id FROM row WHERE id=? OR id LIKE ?",
        (base, pattern, base, pattern))}
    found, used, n = list(keep[:count]), set(keep[:count]), 1
    while len(found) < count:
        candidate = base if n == 1 else f"{base}.{n}"
        if candidate not in taken and candidate not in used:
            found.append(candidate)
            used.add(candidate)
        n += 1
    return found


def _layout(plan, changed):
    """{edition block id: (order, visible)} for every edition block once ``changed`` ({(edition, task id): block
    ids}) is applied. Orders follow the plan's editions, then topological order of the originals' visibility DAG
    (ties broken by original play order), so visible references never point forward or cycle."""
    originals = {b["id"]: b for b in plan.originals}
    rank = {bid: i for i, bid in enumerate(originals)}
    result = {}
    for index, edition in enumerate(plan.data["editions"]):
        tasks = sorted(plan.tasks(edition["id"]), key=lambda t: min(rank.get(b, 0) for b in t["blocks"]))
        owner = {o: t["id"] for t in tasks for o in t["blocks"]}
        deps = {t["id"]: {owner[v] for o in t["blocks"] for v in originals.get(o, {}).get("visible") or []
                          if v in owner and owner[v] != t["id"]} for t in tasks}
        # Kahn's topological sort preserving play-order priority.
        ordered_tasks, placed = [], set()
        remaining = list(tasks)
        while remaining:
            ready = next((t for t in remaining if deps[t["id"]] <= placed), None)
            if ready is None:
                raise ToolError(f"改写版本 {edition['id']} 的任务分组形成循环可见依赖，请调整任务所含原作块")
            ordered_tasks.append(ready)
            placed.add(ready["id"])
            remaining.remove(ready)
        outputs = {t["id"]: changed.get((edition["id"], t["id"]), [b["id"] for b in plan.outputs(t)]) for t in ordered_tasks}
        mapped = {o: outputs[t["id"]] for t in ordered_tasks for o in t["blocks"]}
        order = EDITION_BASE * (index + 1)
        for t in ordered_tasks:
            ids = outputs[t["id"]]
            seen = {e for o in t["blocks"] for v in originals.get(o, {}).get("visible") or [] for e in mapped.get(v, [])}
            for j, bid in enumerate(ids):
                result[bid] = (order, sorted((seen - set(ids)) | set(ids[:j])))
                order += 1
    taken = {bid for ids in changed.values() for bid in ids}
    for k, block in enumerate(b for b in plan.orphans() if b["id"] not in result and b["id"] not in taken):
        result[block["id"]] = (EDITION_BASE * (len(plan.data["editions"]) + 1) + k, block.get("visible") or [])
    return result


def normalize_submit(ctx, args):
    store = ctx.store
    data = common.read_submission(ctx, args.file)
    with locked(store.path):
        plan = Plan(store)
        task, edition = plan.assignment(args.task, ctx.harness["id"], "normalize")
        draft = plan.draft(task)
        if draft is None:
            raise ToolError(f"任务 {task['id']} 还没有改写稿")
        from emt.consistency.inputs import value_signature
        if getattr(args, "expected_inputs", None) != value_signature(draft["body"]):
            raise ToolError("改写稿已更新或缺少摘要：重新取 packet，按新稿整理，并传 --expected-inputs packet.input_signature")
        problems = _check_blocks(store, task, data)
        if problems:
            return {"accepted": False, "task": task["id"], "problems": problems}, 1
        first = store.block(task["blocks"][0])
        current = plan.outputs(task)
        reused = {b["id"]: b for b in current}
        ids = _ids(store, f"{first['id']}.{edition['id']}", len(data["blocks"]), [b["id"] for b in current])
        # Every edition block takes its order and its place in the edition's DAG, this task's new blocks included.
        layout = _layout(plan, {(edition["id"], task["id"]): ids})
        operations = _relayout(plan, layout, ids)
        for bid, submitted in zip(ids, data["blocks"]):
            order, visible = layout[bid]
            block = source_delta.inherit({"id": bid, "order": order, "title": submitted.get("title") or first.get("title"),
                                          "visible": visible, "edition": edition["id"], "derived_from": task["blocks"]}, first)
            if not visible and bid in reused and reused[bid].get("entry"):
                block["entry"] = True
            operations.append({"kind": "block", "op": "replace" if bid in reused else "add", "id": bid, "data": block})
            # Rows keep their ids by position, so an unchanged message keeps its translation.
            old = [r["id"] for r in store.rows(bid)] if bid in reused else []
            old_set = set(old)
            taken = {r[0] for r in store.conn.execute("SELECT id FROM row WHERE id LIKE ?", (f"{bid}:%",))}
            fresh = (f"{bid}:{n:04d}" for n in range(1, 10 ** 6) if f"{bid}:{n:04d}" not in taken)
            row_ids = old[:len(submitted["rows"])] + [next(fresh) for _ in submitted["rows"][len(old):]]
            row_id_set = set(row_ids)
            previous = None
            for rid, row in zip(row_ids, submitted["rows"]):
                value = {"id": rid, **{k: row[k] for k in ROW_FIELDS if k in row}}
                operations.append({"op": "replace", "id": rid, "data": value} if rid in old_set else
                                  {"op": "add", "id": rid, "block": bid, "after": previous, "data": value})
                previous = rid
            operations += [{"op": "exclude", "id": rid} for rid in old if rid not in row_id_set]
        for block in current[len(ids):]:
            operations += [{"op": "exclude", "id": r["id"]} for r in store.rows(block["id"])]
            operations.append({"kind": "block", "op": "exclude", "id": block["id"]})
        try:
            with store.tx(ctx.actor, "source.patch", "source", {"task": task["id"]}):
                result = source_delta.apply(store, operations, source_delta.version(store), ctx.actor, f"adapt {task['id']}")
                records.put_marks(store, ctx.stage.name, ctx.harness["id"],
                                  [{"anchor": f"block:{task['blocks'][0]}", "level": "green", "reason": "整理通过",
                                    "refs": {"draft": draft["id"], "blocks": task["blocks"]}}],
                                  mark_class(edition["id"]), [f"block:{task['blocks'][0]}"], ctx.actor)
        except Conflict:
            raise
        except ToolError as exc:
            return {"accepted": False, "task": task["id"], "problems": [str(exc)]}, 1
        return {"accepted": True, "task": task["id"], "blocks": ids, "changed": len(result["patches"])}


def _relayout(plan, layout, skip):
    """Replace operations putting every edition block outside ``skip`` at its ``layout`` order and visible list."""
    operations = []
    for block in plan.edition_blocks:
        if block["id"] in skip or block["id"] not in layout:
            continue
        order, visible = layout[block["id"]]
        if block.get("order") != order or sorted(block.get("visible") or []) != visible:
            stored = {k: v for k, v in block.items() if k != "row_count"}
            if visible:
                stored.pop("entry", None)
            operations.append({"kind": "block", "op": "replace", "id": block["id"], "data": {**stored, "order": order, "visible": visible}})
    return operations


def prune(store, actor):
    """Exclude orphaned edition blocks with their rows; the blocks that stay take their current layout, so none
    keeps seeing a pruned block."""
    with locked(store.path):
        plan = Plan(store)
        orphans = plan.orphans()
        operations = [{"op": "exclude", "id": r["id"]} for b in orphans for r in store.rows(b["id"])]
        operations += [{"kind": "block", "op": "exclude", "id": b["id"]} for b in orphans]
        operations += _relayout(plan, _layout(plan, {}), {b["id"] for b in orphans})
        if operations:
            source_delta.apply(store, operations, source_delta.version(store), actor, "adapt prune")
        return [b["id"] for b in orphans]


def roles():
    status_cmd = Command("本改写版本各任务的状态：pending / draft / normalized / stale", status,
                         text=plans.status_text("edition", "blocks"))
    task_args, result_text = plans.task_args, plans.result_text
    briefing = Command("本块通用指导，指定版本时包含该版本的指导", brief, brief_args, common.brief_text)
    submit_args = lambda p: plans.submit_args(p, "本角色 packet 的 input_signature")
    return {
        "rewrite": Role("adapt", "改写", {
            "status": status_cmd, "brief": briefing,
            "packet": Command("一个任务的输入：原作原文（小说形式）、翻译指导、说话人、当前稿", rewrite_packet, task_args,
                              rewrite_packet_text),
            "submit": Command("提交改写稿（本目录内的 UTF-8 文本）", rewrite_submit, submit_args, result_text)}),
        "normalize": Role("adapt-normalize", "整理", {
            "status": status_cmd, "brief": briefing,
            "packet": Command("一个任务的输入：改写稿全文、原作逐条原文、说话人列表、现有新块", normalize_packet, task_args,
                              normalize_packet_text),
            "submit": Command('提交整理结果 {"blocks": [{"title"?, "rows": [{"type", "speaker_id", "text", "derived_from"?}]}]}；'
                              '--expected-inputs 传 packet 的 input_signature', normalize_submit, submit_args, result_text)}),
    }


STAGE = Stage(number=8, name="adapt", command="adapt", title="改写", commands={}, roles=roles())
