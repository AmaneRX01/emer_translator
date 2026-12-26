"""Texts, marks and the review board (docs/data-model.md). Every write goes through ``Store.tx``.

A text is one version of the Chinese for one row on one track (``channel:<harness>``,
``rewrite:<harness>``, ``user`` …). A track's current text for a row is its record without a
successor; writing the same body again adds nothing.
"""
from __future__ import annotations

import json

from emt.errors import Conflict, ToolError
from emt.serialization import dumps, now
from emt.consistency.inputs import cached


# ---- texts -------------------------------------------------------------------

WITHDRAWAL = "translation.withdraw"
TEXT_HEAD = "NOT EXISTS (SELECT 1 FROM text s WHERE s.parent=t.id)"
CURRENT_TEXT = f"t.stage!='{WITHDRAWAL}' AND {TEXT_HEAD}"
TEXT_WITHDRAWN = (f"t.stage='{WITHDRAWAL}' OR EXISTS (SELECT 1 FROM text w WHERE w.row=t.row "
                  f"AND w.language=t.language AND w.track=t.track AND w.id>t.id AND w.stage='{WITHDRAWAL}')")


def current_texts(store, track, rows=None, language=None, *, include_withdrawal=False):
    """{row id: text record} of the current text per row on ``track`` (optionally only ``rows``)."""
    from emt.database.translations import language_of
    head = TEXT_HEAD if include_withdrawal else CURRENT_TEXT
    lang = language_of(store, language)
    if rows is None:
        return {r["row"]: dict(r) for r in store.conn.execute(
            f"SELECT * FROM text t WHERE t.track = ? AND t.language = ? AND t.row IS NOT NULL AND {head}", (track, lang))}
    rows = list(dict.fromkeys(rows))
    if not rows:
        return {}
    found = {}
    for start in range(0, len(rows), 500):
        chunk = rows[start:start + 500]
        found.update((r["row"], dict(r)) for r in store.conn.execute(
            f"SELECT * FROM text t WHERE t.track = ? AND t.language = ? AND t.row IN ({','.join('?' * len(chunk))}) AND {head}",
            [track, lang, *chunk]))
    return found


def _put_text(store, track, stage, harness, item, language):
    """Insert one candidate in an existing transaction; return (id, changed)."""
    current = current_texts(store, track, [item["row"]], language, include_withdrawal=True).get(item["row"])
    from emt.database import dependencies
    from emt.consistency.inputs import input_signature, selection_key, source_signature
    signature = source_signature(store, item["row"])
    if not store.row_blocks([item["row"]]):
        raise ToolError("不能向已排除或不存在的原文行提交译文")
    if item.get("source_signature", signature) != signature:
        raise Conflict("原文已变化，请基于当前原文修订提交")
    inputs = dependencies.text_input_specs(store, item["row"], item.get("dependencies"), language, stage, harness)
    if "input_signature" in item and input_signature(
            store, "selection", selection_key(item["row"], language, stage, harness)) != item["input_signature"]:
        raise Conflict("相关输入在生成期间发生变化，请重新读取 packet")
    from emt.translation_terms import positions, record_positions
    spans = item.get("term_positions", [])
    if current and current["stage"] != WITHDRAWAL and current["source_signature"] == signature and dependencies.same_inputs(store, current["id"], inputs) and all(current[k] == item.get(k) for k in ("body", "note")):
        if "term_positions" not in item or positions(store, current["id"]) == spans:
            return current["id"], False
    cur = store.conn.execute(
        "INSERT INTO text(row, track, body, parent, stage, harness, created_at, note, language, source_signature) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)", (item["row"], track, item["body"],
        current["id"] if current else None, stage, harness, item.get("at") or now(), item.get("note"), language, signature))
    dependencies.register(store, f"text:{cur.lastrowid}", 1, inputs)
    record_positions(store.conn, cur.lastrowid, spans)
    return cur.lastrowid, True


@cached
def put_texts(store, track, stage, harness, items, actor, language=None):
    """Write ``items`` [{row, body, note?}] as current texts on ``track``; returns changed row ids."""
    from emt.database import translations
    language = translations.language_of(store, language)
    items = list(items)
    if len({i["row"] for i in items}) != len(items):
        raise ToolError("同一批提交不能包含重复原文行")
    changed = []
    with store.tx(actor, "text.put", track, {"rows": len(items), "stage": stage}):
        for item in items:
            tid, added = _put_text(store, track, stage, harness, item, language)
            translations.candidate(store, tid, actor)
            if added:
                changed.append(item["row"])
    return changed


def block_channel_results(store, block, language):
    """Current channel text IDs per track, in a stable order for optimistic concurrency."""
    results = {}
    for row in store.conn.execute(
        "SELECT t.track,t.id FROM row r JOIN text t ON t.row=r.id WHERE r.block=? AND r.active AND r.translatable "
        f"AND t.language=? AND t.track GLOB 'channel:*' AND {CURRENT_TEXT} ORDER BY t.id", (block, language)
    ):
        results.setdefault(row["track"], []).append(row["id"])
    return results


def withdraw_texts(store, ids):
    """Close current text chains inside the caller's transaction. New submissions extend these chains."""
    at = now()
    store.conn.executemany(
        "INSERT INTO text(row,track,body,parent,stage,harness,created_at,language) "
        "SELECT row,track,'',id,?,harness,?,language FROM text WHERE id=?",
        [(WITHDRAWAL, at, tid) for tid in ids],
    )


def block_withdrawal(store, track, block, language):
    """Latest withdrawal for a dispatch scope, including after its replacement arrives."""
    return store.conn.execute(
        "SELECT COALESCE(MAX(t.id),0) FROM row r JOIN text t ON t.row=r.id "
        "WHERE r.block=? AND t.track=? AND t.language=? AND t.stage=?",
        (block, track, language, WITHDRAWAL),
    ).fetchone()[0]


def text(store, tid):
    row = store.conn.execute("SELECT * FROM text WHERE id = ?", (tid,)).fetchone()
    return dict(row) if row else None


def put_block_text(store, stage, harness, track, block, body, actor, at=None, language=None, inputs=(), note=None):
    """Make ``body`` the current block-anchored text on ``track`` (default: target language) and record the
    anchor block plus ``inputs`` as its inputs; returns its id (the same text from the same inputs adds nothing)."""
    from emt.database import dependencies, translations
    language = language or translations.language_of(store)
    specs = [{"kind": "block", "key": block}, *inputs]
    current = store.current_block_text(block, track, language)
    if (current and current["body"] == body and current["note"] == note
            and dependencies.same_inputs(store, current["id"], specs)
            and not dependencies.stale(store, f"text:{current['id']}", 1)):
        return current["id"]
    with store.tx(actor, "text.put", track, {"block": block}) as c:
        cur = c.execute(
            "INSERT INTO text(block, track, body, parent, stage, harness, created_at, note, language) VALUES (?,?,?,?,?,?,?,?,?)",
            (block, track, body, current["id"] if current else None, stage, harness, at or now(), note, language))
        dependencies.register(store, f"text:{cur.lastrowid}", 1, specs)
        return cur.lastrowid


# ---- marks -------------------------------------------------------------------

def put_marks(store, stage, harness, marks, cls, anchors, actor):
    """Replace this harness's current ``cls`` marks on ``anchors`` with ``marks`` [{anchor, level, reason, refs}]."""
    from emt.consistency.inputs import prefetch_sources, source_signature, value_signature
    anchors = list(anchors)
    marks = list(marks)
    with store.tx(actor, "mark.put", cls, {"anchors": len(anchors), "marks": len(marks)}) as c:
        old = []
        for start in range(0, len(anchors), 400):
            chunk = anchors[start:start + 400]
            old += [r[0] for r in c.execute(
                f"SELECT id FROM mark WHERE class = ? AND harness IS ? AND superseded_by IS NULL "
                f"AND anchor IN ({','.join('?' * len(chunk))})", [cls, harness, *chunk])]
        tids = list({refs.get(field) for m in marks for refs in (m.get("refs") or {},)
                     for field in ("base", "other", "draft") if type(refs.get(field)) is int})
        texts = {}
        for start in range(0, len(tids), 500):
            chunk = tids[start:start + 500]
            texts.update((r["id"], r["body"]) for r in c.execute(
                f"SELECT id,body FROM text WHERE id IN ({','.join('?' * len(chunk))})", chunk))
        prefetch_sources(store, [m["anchor"][4:] for m in marks if m["anchor"].startswith("row:")])
        stamp = now()
        new_ids = []
        for m in marks:
            refs = dict(m.get("refs", {}))
            for field in ("base", "other", "draft"):
                tid = refs.get(field)
                if type(tid) is int and tid in texts:
                    refs[field + "_signature"] = value_signature(texts[tid])
            if m["anchor"].startswith("row:"):
                refs.setdefault("source_signature", source_signature(store, m["anchor"][4:]))
            cur = c.execute("INSERT INTO mark(anchor, class, level, reason, refs, stage, harness, created_at) VALUES (?,?,?,?,?,?,?,?)",
                            (m["anchor"], cls, m["level"], m.get("reason", ""), dumps(refs), stage, harness,
                             m.get("at") or stamp))
            new_ids.append(cur.lastrowid)
        if old:
            # A superseded mark points at the newest mark of the same write (or itself when none replaced it).
            target = new_ids[-1] if new_ids else None
            c.executemany("UPDATE mark SET superseded_by = ? WHERE id = ?", [(target or i, i) for i in old])


def current_marks(store, cls=None, anchors=None, harness=None):
    sql, args = "SELECT * FROM mark WHERE superseded_by IS NULL", []
    if cls is not None:
        sql, args = sql + " AND class = ?", args + [cls]
    if harness is not None:
        sql, args = sql + " AND harness = ?", args + [harness]
    if anchors is None:
        return [{**dict(r), "refs": json.loads(r["refs"])} for r in store.conn.execute(sql + " ORDER BY id", args)]
    anchors = list(dict.fromkeys(anchors))
    if not anchors:
        return []
    found = []
    for start in range(0, len(anchors), 500):
        chunk = anchors[start:start + 500]
        found.extend({**dict(r), "refs": json.loads(r["refs"])} for r in store.conn.execute(
            sql + f" AND anchor IN ({','.join('?' * len(chunk))}) ORDER BY id", args + chunk))
    found.sort(key=lambda r: r["id"])
    return found


# ---- board -------------------------------------------------------------------

def mark_consistent(store, mark, base):
    from emt.consistency.inputs import value_signature, source_signature
    refs = mark["refs"]
    if "base_signature" in refs:
        expected = refs["base_signature"]
        actual = value_signature(base["body"]) if base else ""
        if expected != actual:
            return False
    if mark["anchor"].startswith("row:") and refs.get("source_signature") is not None:
        if refs["source_signature"] != source_signature(store, mark["anchor"][4:]):
            return False
    return True


def board_signature(item):
    """What stances and outcomes are bound to: the item's content (the fields whose edits bump ``rev``) and its
    fixed kind. The blocking flag only schedules the channels' work."""
    from emt.consistency.inputs import value_signature
    return value_signature({k:item.get(k) for k in ("title","body","resolution","status","anchor","kind")})

def _item(row):
    return {**dict(row), "blocking": bool(row["blocking"]), "data": json.loads(row["data"])}


def board_items(store, stage=None):
    sql, args = "SELECT * FROM board_item", []
    if stage is not None:
        sql, args = sql + " WHERE stage = ?", [stage]
    return [_item(r) for r in store.conn.execute(sql + " ORDER BY id", args)]


def board_item(store, iid):
    row = store.conn.execute("SELECT * FROM board_item WHERE id = ?", (iid,)).fetchone()
    if row is None:
        raise ToolError(f"审核区没有条目 {iid}")
    return _item(row)


def board_messages(store, iid):
    return [dict(r) for r in store.conn.execute("SELECT * FROM board_message WHERE item = ? ORDER BY id", (iid,))]


def board_add(store, stage, anchor, kind, title, body, author, blocking, data=None, actor=None, at=None):
    with store.tx(actor or author, "board.add", anchor, {"kind": kind}) as c:
        stamp = at or now()
        cur = c.execute("INSERT INTO board_item(stage, anchor, kind, title, body, author, blocking, status, resolution, rev,"
                        " data, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (stage, anchor, kind, title, body, author, int(blocking), "open", "", 1, dumps(data or {}), stamp, stamp))
        return cur.lastrowid


def board_edit(store, iid, rev, changes, actor):
    """User edit of title/body/status/resolution/anchor/blocking; ``rev`` must be current. Content edits bump rev."""
    allowed = {"title", "body", "status", "resolution", "anchor", "blocking"}
    if set(changes) - allowed:
        raise ToolError(f"不能修改 {', '.join(sorted(set(changes) - allowed))}")
    event = {}
    with store.tx(actor, "board.edit", str(iid), event) as c:
        item = board_item(store, iid)
        if rev != item["rev"]:
            raise Conflict(f"条目 {iid} 已被修改（当前 rev {item['rev']}），请刷新后再改")
        merged = {**{k: item[k] for k in allowed}, **changes}
        if merged["status"] not in ("open", "resolved", "dismissed"):
            raise ToolError("status 只能是 open、resolved、dismissed")
        if merged["status"] == "resolved" and not str(merged["resolution"]).strip():
            raise ToolError("resolved 必须写 resolution（结论）")
        content = any(merged[k] != item[k] for k in ("title", "body", "status", "resolution", "anchor"))
        if content and item["data"].get("persist", {}).get("state") == "local":
            event["anchors"] = sorted({item["anchor"], merged["anchor"]})
        cur = c.execute(
            "UPDATE board_item SET title=?, body=?, status=?, resolution=?, anchor=?, blocking=?, rev=?, updated_at=? "
            "WHERE id=? AND rev=?",
            (merged["title"], merged["body"], merged["status"], merged["resolution"], merged["anchor"],
             int(bool(merged["blocking"])), item["rev"] + int(content), now(), iid, rev))
        if cur.rowcount != 1:
            raise Conflict(f"条目 {iid} 已被修改，请刷新后再改")
    return board_item(store, iid)


def board_message(store, iid, author, kind, text, actor=None, at=None):
    """A reply (kind ``reply``) or a stance (``agree``/``applied``/``object``) on the item's current content."""
    with store.tx(actor or author, "board.message", str(iid), {"kind": kind}) as c:
        item = board_item(store, iid)
        ts = at or now()
        c.execute("INSERT INTO board_message(item, author, kind, text, at, item_signature) VALUES (?,?,?,?,?,?)",
                  (iid, author, kind, text, ts, board_signature(item)))
        c.execute("UPDATE board_item SET updated_at = ? WHERE id = ?", (ts, iid))


def board_set_data(store, iid, data, actor, action="board.persist"):
    event = {}
    with store.tx(actor, action, str(iid), event) as c:
        item = board_item(store, iid)
        if any(d.get("persist", {}).get("state") == "local" for d in (item["data"], data)):
            event["anchors"] = [item["anchor"]]
            # Also install the lookup index for existing projects without changing their storage format.
            c.execute("CREATE INDEX IF NOT EXISTS board_block ON board_item(stage,anchor,status)")
        c.execute("UPDATE board_item SET data = ?, updated_at = ? WHERE id = ?", (dumps(data), now(), iid))


def local_decisions(store, block):
    """Only current local outcomes for this block. Never forward discussion, other blocks or proposals."""
    from emt.consistency.inputs import block_rows, memo
    def load():
        result, rows = [], None
        for row in store.conn.execute("SELECT * FROM board_item WHERE stage='translate' AND anchor=? "
                                      "AND status='resolved' ORDER BY id", ("block:" + block,)):
            item = _item(row)
            persist = item["data"].get("persist", {})
            if persist.get("state") != "local" or persist.get("item_signature") != board_signature(item):
                continue
            scope = item["data"].get("rows", [])
            if scope:
                if rows is None:
                    rows = {r["id"] for r in block_rows(store, block) if r.get("translatable", True)}
                scope = [rid for rid in scope if rid in rows]
                if not scope:
                    continue
            result.append({"rows": scope, "resolution": item["resolution"]})
        return result
    return memo(store, ("local_decisions", block), load)


# ---- decisions -----------------------------------------------------------------

def current_decisions(store, anchors=None, stage=None, language=None, include_stale=False):
    from emt.database import translations
    language = translations.language_of(store, language)
    sql, args = ("SELECT d.* FROM decision d JOIN text t ON t.id = d.text "
                 "WHERE d.superseded_by IS NULL AND t.language = ?"), [language]
    if stage is not None:
        sql, args = sql + " AND d.stage = ?", args + [stage]
    found = {}
    if anchors is None:
        for r in store.conn.execute(sql, args):
            found[r["anchor"]] = {**dict(r), "marks": json.loads(r["marks"])}
    else:
        anchors = list(dict.fromkeys(anchors))
        for start in range(0, len(anchors), 500):
            chunk = anchors[start:start + 500]
            for r in store.conn.execute(sql + f" AND anchor IN ({','.join('?' * len(chunk))})", args + chunk):
                found[r["anchor"]] = {**dict(r), "marks": json.loads(r["marks"])}
    if not include_stale:
        row_anchors = [a for a in found if a.startswith("row:")]
        if row_anchors:
            translations.prefetch(store, [a[4:] for a in row_anchors], language)
        # A decision stands while it is the row's consistent final text.
        for anchor in row_anchors:
            final = translations._view(store, anchor[4:], language)["phases"].get("final")
            if not final or not final["consistent"] or final["text"] != found[anchor]["text"]:
                del found[anchor]
    return found


def _decide(store, stage, items, by, language, sync=True, actor=None):
    from emt.database import translations
    current = current_decisions(store, [i["anchor"] for i in items], language=language, include_stale=True)
    c = store.conn
    for i in items:
        t = text(store, i["text"])
        if t is None or t["language"] != language or i["anchor"] != f"row:{t['row']}":
            raise ToolError("裁定文字必须属于该原文行和目标语言")
        old = current.get(i["anchor"])
        if not (old and old["text"] == i["text"] and old["note"] == i.get("note", "") and old["stage"] == stage and old["by"] == by):
            cur = c.execute("INSERT INTO decision(anchor, text, note, marks, stage, by, at) VALUES (?,?,?,?,?,?,?)",
                            (i["anchor"], i["text"], i.get("note", ""), dumps(i.get("marks", [])), stage, by, i.get("at") or now()))
            if old:
                c.execute("UPDATE decision SET superseded_by = ? WHERE id = ?", (cur.lastrowid, old["id"]))
        if sync:
            translations._append(store, i["text"], "final", actor or by,
                                 "machine" if (actor or by).startswith("harness:") else "human",
                                 i.get("note", ""), at=i.get("at"))


def decide(store, stage, items, by, actor=None, language=None):
    """Make each item {anchor, text, note, marks} the current decision for its anchor (one write)."""
    from emt.database.translations import language_of
    language = language_of(store, language)
    if len({i["anchor"] for i in items}) != len(items):
        raise ToolError("同一批裁定不能包含重复原文行")
    with store.tx(actor or by, "decision.put", stage, {"anchors": len(items)}) as c:
        _decide(store, stage, items, by, language, actor=actor)
