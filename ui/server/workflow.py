"""Stage workflow views (GET) and user actions (POST) for the review UI.

Views read through the read-only pool. Actions are mapped onto the administrator commands
(``emt.commands.run``) so the UI and the CLI share one implementation and one set of checks.
"""
from __future__ import annotations

import argparse
from functools import cache
import json
from types import SimpleNamespace

from emt import commands, stages
from emt.consistency.inputs import cached
from emt.documents import guides, catalog as docs
from emt.knowledge import view as knowledge_view, service as knowledge
from emt.errors import Conflict, ToolError
from emt.workflows.loop import Loop
from emt.database import records, translations
from emt.stages import common
from emt.stages.purify import Purify
from emt.validation.common import strings
from emt.workflows import products

from api import RequestError


def workbench_stage(requested, name):
    """URLs name the workbench's stage."""
    if requested != name:
        raise RequestError("未知工作阶段")
    return name


# ---- views -------------------------------------------------------------------

def overview(store):
    harnesses = store.harnesses()
    by_stage = {}
    for h in harnesses:
        by_stage.setdefault(h["stage"], []).append({"id": h["id"], "role": h["data"].get("role"), "status": h["status"]})
    out = [{"name": name, "folder": s.folder, "title": s.title, "harnesses": by_stage.get(name, [])}
           for name, s in stages.registry().items()]
    counts = dict(store.conn.execute(
        "SELECT substr(k.key, 1, instr(k.key, ':') - 1) AS kind, COUNT(*) FROM knowledge_item k "
        "WHERE k.rev = (SELECT MAX(rev) FROM knowledge_item j WHERE j.key = k.key) AND NOT k.deleted GROUP BY kind"))
    return {"stages": out, "knowledge": {kind: counts.get(kind, 0) for kind in knowledge.KINDS},
            "language": translations.language_of(store), "editions": products.by_edition(store)}


def questions(store):
    from emt.stages import unification
    return {"questions": unification.questions(store)}


def shared(store, prefix):
    if prefix not in ("term","world","rule","guide","synopsis","meta"):
        raise RequestError("未知种类")
    if prefix=="guide":
        return {"items":[{"key":f"guide:{g['file']}","data":g} for g in guides.guides(store)]}
    if prefix=="meta":
        return {"items":[{"key":f"meta:{k}","data":v} for k,v in docs.meta(store).items()]}
    from emt.database.dependencies import stale
    from emt.consistency.inputs import input_signature
    return {"items":[{"key":i["key"],"data":i["data"],"token":input_signature(store,"knowledge",i["key"]),
                       "consistent":not bool(stale(store,f"knowledge:{i['key']}",i["rev"]))}
                     for i in store.knowledge_items(prefix+":")]}


def loop_view(store, stage, catalog=False, progress_only=False, verify=False):
    stage = workbench_stage(stage, "translate")
    loop = Loop(store)
    if not loop.configured:
        view = {"configured": False, "stage": stage}
        if not catalog and (problems := loop.admission_problems(use_index=not progress_only or verify)):
            view["admission_problems"] = problems
        elif not catalog:
            from emt.stages import binding_review
            if binding_review.status(store) == "pending":
                view["admission_problems"] = [binding_review.PENDING]
        return view
    channels = list(loop.config.get("channels") or {})
    if catalog:
        return {"configured": True, "stage": stage, "channels": channels, "tasks": loop.tasks}
    return loop_progress(store, loop, channels, progress_only, verify)


@cached
def loop_progress(store, loop, channels, progress_only=False, verify=False):
    # Polling submission counts must work without opening the consistency index.
    admission = loop.admission_problems(use_index=not progress_only or verify)
    if progress_only and verify and not admission:
        checked = {h: loop.progress(h) for h in channels}
        by_block = {h: {t["block"]: t for t in p["tasks"]} for h, p in checked.items()}
        # Only need substitution flags from SQL; submitted count follows from checked states.
        blocks = loop.blocks
        language = translations.language_of(store)
        counts, submissions, marked = {}, {}, {h: set() for h in channels}
        for start in range(0, len(blocks), 400):
            chunk = blocks[start:start + 400]
            scope = f"r.active AND r.translatable AND r.block IN ({','.join('?' * len(chunk))})"
            counts.update(store.conn.execute(f"SELECT r.block,count(*) FROM row r WHERE {scope} GROUP BY r.block", chunk))
            for block, trk, n, flagged in store.conn.execute(
                f"SELECT r.block, t.track, COUNT(DISTINCT r.id), MAX(p.text_id IS NOT NULL) FROM row r JOIN text t ON t.row=r.id "
                f"LEFT JOIN term_positions p ON p.text_id=t.id WHERE {scope} AND t.language=? AND t.track GLOB 'channel:*' "
                f"AND {records.CURRENT_TEXT} GROUP BY r.block, t.track", [*chunk, language]):
                hid = trk.removeprefix("channel:")
                if hid in marked:
                    submissions[hid, block] = n
                    if flagged:
                        marked[hid].add(block)
        view = {
            "configured": True, "stage": loop.stage, "channels": channels,
            "term_channels": [h["id"] for h in store.harnesses()
                              if h["id"] in channels and h["data"].get("term_substitution", False)],
            "current": {h: p["current"] for h, p in checked.items()},
            "submitted": {h: sum(submissions.get((h, t["block"]), 0) == counts.get(t["block"], 0)
                                 and t["state"] not in ("skipped", "context") for t in p["tasks"])
                          for h, p in checked.items()},
            "handoff_problems": [*loop.handoff_problems(channels), *rewrite_assignment_problems(store, loop, channels)],
            "tasks": [{
                **t,
                "states": {h: by_block[h][t["block"]]["state"] for h in channels},
                "stale": {h: len(by_block[h][t["block"]]["stale"]) for h in channels if by_block[h][t["block"]].get("stale")},
                "marked_channels": [h for h in channels if t["block"] in marked[h]],
            } for t in loop.tasks],
        }
        return view
    progress = loop.progress_summary(channels) if progress_only else {h: loop.progress(h) for h in channels}
    states = {h: {t["block"]: t["state"] for t in p["tasks"]} for h, p in progress.items()}
    view = {"configured": True, "stage": loop.stage, "channels": channels,
            "tasks": [{**t, "states": {h: states[h][t["block"]] for h in channels}} for t in loop.tasks]}
    if admission:
        view["admission_problems"] = admission
    if progress_only:
        view["term_channels"] = [h["id"] for h in store.harnesses()
                                 if h["id"] in channels and h["data"].get("term_substitution", False)]
        view["current"] = {h: None if admission else p["current"] for h, p in progress.items()}
        view["submitted"] = {h: sum(t["submitted"] for t in p["tasks"]) for h, p in progress.items()}
        marked_blocks = {h: {t["block"] for t in p["tasks"] if t["has_substitutions"]} for h, p in progress.items()}
        for task in view["tasks"]:
            task["marked_channels"] = [h for h in channels if task["block"] in marked_blocks[h]]
        if verify and admission:
            view["handoff_problems"] = admission
    else:
        view["convergence"] = loop.convergence(channels)
    return view


def rewrite_assignment_problems(store, loop, channels):
    """Account for configured rewrite sources outside the assignments the translation loop just checked."""
    from emt.stages.rewrite import Plan, compose_sources, source_problems
    if not store.config_item("rewrite:compose"):
        return []
    plan = Plan(store, "compose")
    blocks = set(loop.blocks)
    confirmed = loop.confirmed()
    problems = []
    for task in plan.tasks():
        block = task["block"]
        sources = plan.group(task)["sources"]
        if block not in blocks or (block not in confirmed and all(
                h in channels and loop.accepts(h, block) == "translate" for h in sources)):
            continue
        _, issues = compose_sources(store, block, sources)
        problems.extend(f"{task['id']}（来源 {'、'.join(sources)}）{detail}" for detail in source_problems(issues))
    return problems


def board(store):
    return {"items": records.board_items(store)}


def board_item(store, iid):
    item = records.board_item(store, iid)
    return {**item, "thread": records.board_messages(store, iid)}


def rewrite_view(store, stage, catalog=False, channel=None, block=None, verify=False):
    stage = workbench_stage(stage, "compose")
    from emt.stages.rewrite import Plan
    detail = channel is not None or block is not None
    if detail and not (channel and block):
        raise RequestError("请选择重写通道和剧情块")
    try:
        plan = Plan(store, stage)
    except ToolError:
        if detail:
            raise RequestError("尚未登记重写计划", 404) from None
        return {"configured": False}
    if detail:
        return rewrite_detail(store, plan, channel, block, verify)
    if catalog:
        return {"configured": True, "channels": plan.data["channels"], "tasks": plan.tasks()}
    return rewrite_progress(store, plan, verify)


def rewrite_task(store, plan, task, verify):
    result = {**task, "state": plan.state(task)}
    if verify:
        from emt.stages.rewrite import compose_sources
        _, result["upstream"] = compose_sources(store, task["block"], plan.group(task)["sources"])
    return result


def rewrite_detail(store, plan, channel, block, verify):
    task = next((t for t in plan.tasks(channel) if t["block"] == block), None)
    if task is None:
        raise RequestError("该剧情块不在此通道的重写清单中", 404)
    draft = plan.draft(channel, block)
    rows = [row for row in store.rows(block) if row.get("translatable", True)]
    texts = records.current_texts(store, f"rewrite:{channel}", [row["id"] for row in rows])
    speakers = store.speakers() if texts else {}
    return {**rewrite_task(store, plan, task, verify), "draft": draft["body"] if draft else None,
            "rows": [{"id": row["id"], "speaker": common.speaker_name(speakers, row), "body": texts[row["id"]]["body"]}
                     for row in rows if row["id"] in texts]}


@cached
def rewrite_progress(store, plan, verify):
    return {"configured": True, "channels": plan.data["channels"],
            "tasks": [rewrite_task(store, plan, t, verify) for t in plan.tasks()]}


def adapt_view(store, catalog=False):
    """Stage 8: the editions, their tasks with the edition blocks each produced, and leftover edition blocks.
    The full view is the plan's report (``adapt status``), which adds each task's state and the completeness."""
    from emt.stages.adapt import Plan
    originals = [{"id": b["id"], "title": b.get("title"), "row_count": b["row_count"]} for b in store.blocks(None)]
    try:
        plan = Plan(store)
    except ToolError:
        return {"configured": False, "originals": originals}
    view = {"configured": True, "editions": plan.data["editions"], "originals": originals}
    if not catalog:
        return {**view, **plan.report()}
    # Choosing blocks needs the tasks and leftovers but not the states, which cost a few reads per task.
    tasks = [{**t, "outputs": [b["id"] for b in plan.outputs(t)]} for t in plan.tasks()]
    current = {t["id"] for t in tasks}
    return {**view, "tasks": tasks, "dropped": [t["id"] for t in plan.data["tasks"] if t["id"] not in current],
            "orphans": [{"id": b["id"], "edition": b["edition"], "title": b.get("title"),
                         "derived_from": b.get("derived_from") or []} for b in plan.orphans()]}


def _purify(store, stage):
    try:
        return Purify(store)
    except ToolError:
        return None


def decide_status(store, stage, catalog=False):
    stage = workbench_stage(stage, "review")
    p = _purify(store, stage)
    if p is None:
        return {"configured": False, "stage": stage}
    if catalog:
        # Choosing a batch only needs the directory. Computing every line's
        # consistency and every audit mark can wait until progress is requested.
        totals = dict(store.conn.execute("SELECT block,COUNT(*) FROM row WHERE active AND translatable GROUP BY block"))
        blocks = [{"block": b, "rows": totals.get(b, 0)} for b in p.blocks]
    else:
        from emt.commands.review import status
        blocks = status(store, p)["blocks"]
    return {"configured": True, "stage": stage, "blocks": blocks, "core": p.data["core"], "alternatives": p.data["alternatives"],
            "overrides": p.data.get("overrides", {})}


@cached
def decide_block(store, stage, block):
    stage = workbench_stage(stage, "review")
    p = _purify(store, stage)
    if p is None or block not in p.blocks:
        raise RequestError("该块不在定稿范围内", 404)
    speakers = store.speakers()
    rows_in_block = p.rows(block)
    ids = [r["id"] for r in rows_in_block]
    base = p.base(block)
    tracks = {t: records.current_texts(store, t, ids) for t in dict.fromkeys([p.core_track(block), *p.alternatives(block)])}
    decided = records.current_decisions(store, [f"row:{r}" for r in ids])
    all_marks = records.current_marks(store, anchors=[f"row:{r}" for r in ids])
    marks = {}
    for m in all_marks:
        marks.setdefault(m["anchor"][4:], []).append(m)
    block_marks = records.current_marks(store, anchors=[f"block:{block}"])
    from emt.commands.review import candidate_stale, triage
    left = set(triage(store, p, block, all_marks)[1])
    rows = []
    for r in rows_in_block:
        rid = r["id"]
        b = base.get(rid)
        d = decided.get(f"row:{rid}")
        rows.append({
            "id": rid, "type": r["type"], "speaker": common.speaker_name(speakers, r), "source": r["text"],
            "base": {"id": b["id"], "body": b["body"], "track": b["track"], "stale": candidate_stale(store, rid, b)} if b else None,
            "decision": {"text": d["text"], "stage": d["stage"], "note": d["note"], "at": d["at"]} if d else None,
            "open": rid in left,
            "candidates": [{"track": t, "id": v[rid]["id"], "body": v[rid]["body"]} for t, v in tracks.items() if rid in v],
            "marks": [{"id": m["id"], "class": m["class"], "level": m["level"], "reason": m["reason"],
                       "harness": m["harness"], "current": records.mark_consistent(store, m, b),
                       "alternative": m["refs"].get("alternative"), "rule": m["refs"].get("rule")}
                      for m in marks.get(rid, [])],
        })
    view = knowledge_view.View(store)
    readers = {}
    for t in store.conn.execute("SELECT * FROM text t WHERE t.block = ? AND t.language = ? AND t.track LIKE 'reader:%' AND NOT EXISTS "
                                "(SELECT 1 FROM text s WHERE s.parent = t.id)", (block, translations.language_of(store))):
        readers[t["track"]] = t["body"]
    synopsis = {"project": (view.synopsis(block) or {}).get("summary"), "readers": readers,
                "marks": [{"class": m["class"], "level": m["level"], "reason": m["reason"],
                           "diffs": m["refs"].get("diffs", [])} for m in block_marks]}
    return {"block": block, "rows": rows, "synopsis": synopsis}


def decide_next(store, stage, block=None, row=None):
    """The first open row after ``row`` of ``block`` in plan order, wrapping round to the rows before it.
    Blocks are triaged one at a time and the scan stops at the first hit, so a jump does not wait for
    every block's progress."""
    stage = workbench_stage(stage, "review")
    p = _purify(store, stage)
    if p is None:
        raise RequestError("尚未登记", 404)
    from emt.commands.review import triage
    blocks = p.blocks
    at = blocks.index(block) if block in blocks else -1
    # The starting block is visited twice: its rows after ``row`` first, those up to ``row`` last.
    order = [*blocks[at:], *blocks[:at]] if at >= 0 else blocks
    if at >= 0:
        order.append(block)
    for i, b in enumerate(order):
        left = triage(store, p, b)[1]
        if b == block and row is not None:
            ids = [r["id"] for r in p.rows(b)]
            cut = ids.index(row) + 1 if row in ids else 0
            after = set(ids[cut:])
            left = [r for r in left if (r in after) == (i == 0)]
        if left:
            return {"block": b, "row": left[0]}
    return {"block": None, "row": None}


def reader_reports(layout, project, store):
    """User-initiated only. The comparison role and block views never read these files."""
    reports = []
    for h in store.harnesses():
        if h["stage"] != "review" or h["status"] != "active" or h["data"].get("role") != "reader":
            continue
        folder = layout.harness(project, stages.get("review").folder, h["id"])
        path = folder / "report.md"
        if not path.is_file() or str(folder.resolve()) != h["path"] or path.resolve() != folder.resolve() / "report.md":
            continue
        body, error = guides.read_body(path)
        reports.append({"harness": h["id"], "body": body, "error": error})
    return {"reports": reports}


def get(store, name, q):
    parts = name.split("/")
    if name == "translation-terms/location":
        from emt.documents import term_table
        return term_table.location(store.project_dir)
    if name == "translation-terms":
        from emt.documents import term_table
        return term_table.settings(store)
    if parts[0] == "questions":
        return questions(store)
    if parts[0] == "shared":
        return shared(store, q.get("prefix", "rule"))
    if parts[0] == "loop" and len(parts) == 2:
        return loop_view(store, parts[1], q.get("catalog") == "1", q.get("progress") == "1", q.get("verify") == "1")
    if parts[0] == "board":
        return board_item(store, int(parts[1])) if len(parts) == 2 else board(store)
    if name == "adapt":
        return adapt_view(store, q.get("catalog") == "1")
    if parts[0] == "rewrite" and len(parts) == 2:
        return rewrite_view(store, parts[1], q.get("catalog") == "1", q.get("channel"), q.get("block"), q.get("verify") == "1")
    if parts[0] == "decide" and len(parts) == 2:
        return decide_block(store, parts[1], q["block"]) if q.get("block") else decide_status(store, parts[1], q.get("catalog") == "1")
    if parts[0] == "decide" and parts[2:] == ["next"]:
        return decide_next(store, parts[1], q.get("block") or None, q.get("row") or None)
    if name in ("product", "product/status"):
        return (products.summary if name.endswith("/status") else products.view)(store, q.get("language"), q.get("block"),
                                                                                    q.get("edition"))
    if parts[0] == "guides":
        return guides_view(store)
    if parts[0] == "guide" and parts[1:] == ["preview"]:
        return guides.preview(store, q.get("scope", ""), q.get("block") or None, q.get("edition") or None)
    raise RequestError("接口不存在", 404)


def guides_view(store):
    defs = guides.tagdefs(store)
    scopes = guides.scopes()
    # A body file that is not UTF-8 is listed apart (and in ``problems``) so the rest of the page still works.
    unreadable = guides.unreadable(store)
    unlisted = [{"file": f, "body": guides.body_of(store, f)[0]} for f in guides.unlisted(store) if f not in unreadable]
    stored_tags = {i["key"].removeprefix("blocktags:"): i["data"] for i in store.knowledge_items("blocktags:")}
    override_speakers = docs.speaker_assignments(store)
    block_speakers = {}
    for r in store.conn.execute("SELECT id,block,speaker_id,data FROM row WHERE active"):
        sp = override_speakers.get(r["id"], r["speaker_id"])
        s = block_speakers.setdefault(r["block"], set())
        if sp:
            s.add(sp)
        raw = r["data"]
        if '"segments"' in raw:
            for seg in json.loads(raw).get("segments") or ():
                if seg_sp := seg.get("speaker_id", sp):
                    s.add(seg_sp)
    blocks_out = []
    for b in store.blocks():
        bid = b["id"]
        entry = stored_tags.get(bid)
        if entry is not None:
            registered, excluded = entry.get("tags", []), entry.get("excluded", [])
        elif b.get("derived_from"):
            inherited = set()
            for origin in b["derived_from"]:
                inherited.update(stored_tags.get(origin, {}).get("tags", []))
            registered, excluded = sorted(inherited.intersection(defs)), []
        else:
            registered, excluded = [], []
        effective = guides.effective_tags(defs, registered, block_speakers.get(bid, set()), excluded)
        blocks_out.append({"id": bid, "title": b.get("title"), "stored": entry.get("tags", []) if entry else [], "tags": effective})
    plan = store.config_item("adapt:adapt")
    return {"guides": guides.guides(store), "unlisted": unlisted, "returned": sorted(guides.returned(store)),
            "editions": [e["id"] for e in plan["data"]["editions"]] if plan else [],
            "invalid": guides.invalid(store), "problems": guides.problems(store),
            "unreadable": [{"file": f, "problem": p} for f, p in unreadable.items()],
            "matrix": {k: v for k, v in guides.matrix(store).items() if k in scopes}, "scopes": scopes,
            "tags": [{"tag": t, **d} for t, d in defs.items()],
            "blocks": blocks_out}


# ---- actions -----------------------------------------------------------------

# Field kinds of request bodies; "?" also allows null. A tuple lists the allowed values.
S, OS, I, OI, B, ANY = "str", "str?", "int", "int?", "bool", "any"
L, OL, SL, OSL = "[str]", "[str]?", "str|[str]", "str|[str]?"
KIND_LABELS = {"str": "字符串", "int": "整数", "bool": "true 或 false", "[str]": "字符串数组",
               "str|[str]": "字符串或字符串数组"}


@cache
def cli_options(group, action):
    """{dest: argparse action} of an administrator command: its choices are the UI's too."""
    def command(parser, name):
        return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices[name]
    return {a.dest: a for a in command(command(commands.parser([group]), group), action)._actions}


def choices(group, action, dest, *extra):
    return (*cli_options(group, action)[dest].choices, *extra)


ACTIONS = {
    "loop/term-substitution": ("harness", "term-substitution", {"hid": S, "state": ("on", "off")}),
    "translation-terms": ("source", "translation-terms", {"entries": ANY, "expected": S}),
    "translation-terms/location": ("source", "translation-terms-location", {"path": S, "expected": S}),
    # path: (group, action, {body field: kind}); a field is required unless its kind allows null or it has
    # a default (``DEFAULTS``).
    "loop/add-blocks": ("loop", "add-blocks", {"block": L}),
    "loop/remove-blocks": ("loop", "remove-blocks", {"block": L}),
    "loop/retranslate": ("loop", "retranslate", {"block": S, "channel": S, "expected": S}),
    "decide/review/add-blocks": ("review", "add-blocks", {"block": L}),
    "decide/review/remove-blocks": ("review", "remove-blocks", {"block": L}),
    "adapt/add-blocks": ("adapt", "add-blocks", {"block": L, "edition": OL}),
    "adapt/prune": ("adapt", "prune", {}),
    "unify/answer": ("unify", "answer", {"question": S, "option": OS, "text": OS, "unresolved": B, "note": S}),
    "board/edit": ("board", "edit", {"id": I, "rev": I, "title": OS, "body": OS, "resolution": OS,
                                     "status": choices("board", "edit", "status", None),
                                     "blocking": (True, False, *choices("board", "edit", "blocking", None))}),
    "board/reply": ("board", "reply", {"id": I, "text": S}),
    "board/decide": ("board", "decide", {"id": I, "decision": choices("board", "decide", "decision"), "rev": I,
                                         "target": choices("board", "decide", "target", None), "scope": OS,
                                         "proposal": OS, "note": S}),
    "decide/review/set": ("review", "set", {"row": S, "use": OS, "text": OS, "note": S}),
    "decide/review/inspect": ("review", "inspect", {"block": SL, "row": OSL}),
    # expected: the inspection token, or {row: text id} for the texts shown
    "decide/review/confirm": ("review", "confirm", {"block": SL, "row": OSL, "expected": ANY, "allow_stale": B}),
    "decide/review/accept": ("review", "accept", {"block": OSL}),
    "end/set": ("end", "set", {"row": S, "use": OS, "text": OS, "expected": OS, "expected_inputs": OS}),
    "guide/set": ("guide", "set", {"file": S, "title": OS, "stage": L, "tag": OL, "text": OS, "reveal_after": OS,
                                  "edition": OL}),
    "guide/remove": ("guide", "remove", {"file": S}),
    "tags/edit-block": ("tags", "edit-block", {"block": S, "add": L, "remove": L}),
    "tags/edit-guides": ("tags", "edit-guides", {"tag": S, "add": L, "remove": L}),
}
# Values of omitted fields that are not null.
DEFAULTS = {"note": "", "actor": "user", "unresolved": False, "allow_stale": False}


def fits(value, kind):
    if isinstance(kind, tuple):
        return any(type(value) is type(choice) and value == choice for choice in kind)
    if value is None:
        return kind.endswith("?") or kind == ANY
    return {"str": isinstance(value, str), "int": type(value) is int, "bool": type(value) is bool, "any": True,
            "[str]": strings(value), "str|[str]": isinstance(value, str) or strings(value)}[kind.rstrip("?")]


def checked(fields, body):
    """Body values over the defaults, each of its declared kind: a wrong type is the caller's error (400)."""
    extra = set(body) - set(fields)
    if extra:
        raise RequestError(f"多余字段: {', '.join(sorted(extra))}")
    for field, kind in fields.items():
        if field in body and not fits(body[field], kind):
            expected = ("、".join(json.dumps(c, ensure_ascii=False) for c in kind) if isinstance(kind, tuple)
                        else KIND_LABELS[kind.rstrip("?")] + ("或 null" if kind.endswith("?") else ""))
            raise RequestError(f"字段 {field} 必须是 {expected}")
        if field not in body and field not in DEFAULTS and not fits(None, kind):
            raise RequestError(f"缺少字段 {field}")
    return {**{k: DEFAULTS.get(k) for k in fields}, **body}


def post(layout, project, path, body):
    if path not in ACTIONS:
        raise RequestError("接口不存在", 404)
    if not isinstance(body, dict):
        raise RequestError("请求必须是对象")
    group, action, fields = ACTIONS[path]
    values = checked(fields, body)
    if group == "guide":
        values["body"] = None
    if group == "review" and action == "accept" and isinstance(values.get("block"), str):
        values["block"] = [values["block"]]
    if action in ("confirm", "inspect") and isinstance(values.get("row"), str):
        values["row"] = [values["row"]]
    if group == "board" and isinstance(values.get("blocking"), bool):
        values["blocking"] = "yes" if values["blocking"] else "no"
    args = SimpleNamespace(group=group, action=action, name=project, **values)
    try:
        result = commands.run(layout, args)
    except Conflict as exc:
        raise RequestError(str(exc), 409) from exc
    payload, code = result if isinstance(result, tuple) else (result, 0)
    if code:
        raise RequestError("；".join(payload.get("problems", [])) if isinstance(payload, dict) else str(payload))
    return payload
