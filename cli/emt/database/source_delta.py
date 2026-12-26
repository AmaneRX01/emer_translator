"""Append source patches and update the current source in the same transaction."""
from collections import defaultdict
from copy import deepcopy
import json

from emt.database.project_lock import locked
from emt.errors import Conflict, ToolError
from emt.serialization import dumps, now

KINDS = ("chapter", "block", "speaker", "row", "extra")


def token(store):
    """Content hash of the current source: blocks with their rows, speakers, chapters, extras."""
    from emt.consistency.hashes import Encoder
    from emt.consistency.inputs import memo
    from emt.serialization import hasher
    def build():
        encoder, entries = Encoder(), {}
        rows_by_block = defaultdict(list)
        for r in store.conn.execute("SELECT block,data FROM row WHERE active ORDER BY block,ord"):
            rows_by_block[r["block"]].append(json.loads(r["data"]))
        for r in store.conn.execute("SELECT id,data FROM block WHERE active"):
            entries["block:" + r["id"]] = encoder.merkle({"data": json.loads(r["data"]), "rows": rows_by_block.get(r["id"], [])})
        for sid, data in store.speakers().items():
            entries["speaker:" + sid] = encoder.merkle(data)
        for r in store.conn.execute("SELECT id,data FROM chapter WHERE active"):
            entries["chapter:" + r["id"]] = encoder.merkle(json.loads(r["data"]))
        for r in store.conn.execute("SELECT name,content FROM source_extra WHERE active"):
            entries["extra:" + r["name"]] = encoder.merkle(r["content"])
        return hasher(b"source-root\0" + b"".join(k.encode() + b"\0" + h for k, h in sorted(entries.items()))).hexdigest()
    return memo(store, "source_token", build)


def version(store):
    return store.conn.execute("SELECT COALESCE(MAX(id),0) FROM source_batch").fetchone()[0]


def head(store, kind, key):
    r = store.conn.execute("SELECT * FROM source_patch WHERE kind=? AND key=? ORDER BY id DESC LIMIT 1", (kind, key)).fetchone()
    return dict(r) if r else None


def _snapshot(store):
    objects = {k: {} for k in KINDS}
    for kind in KINDS:
        table = "source_extra" if kind == "extra" else kind
        for r in store.conn.execute(f"SELECT * FROM {table}"):
            key = r["name"] if kind == "extra" else r["id"]
            item = {"data": r["content"] if kind == "extra" else json.loads(r["data"]), "active": r["active"]}
            if kind in ("row", "block", "chapter"):
                item["ord"] = r["ord"]
            if kind == "row":
                item["block"] = r["block"]
            objects[kind][key] = item
    return objects


def _row_orders(rows):
    """{block: active row ids in play order}."""
    orders = defaultdict(list)
    for key, value in sorted(rows.items(), key=lambda p: p[1]["ord"]):
        if value["active"]:
            orders[value["block"]].append(key)
    return orders


def _renumber(objects, order):
    """Active rows keep ``ord`` equal to their position, so a patch's ``before`` locates the row for revert."""
    for pos, rid in enumerate(order):
        objects["row"][rid]["ord"] = pos


def _validate(objects):
    from emt.validation.source import Source
    live = {kind: {k: v for k, v in items.items() if v["active"]} for kind, items in objects.items()}
    ordered = lambda kind: [v["data"] for v in sorted(live[kind].values(), key=lambda v: v.get("ord", 0))]
    rows = {b: [] for b in live["block"]}
    for v in sorted(live["row"].values(), key=lambda v: v["ord"]):
        if v["block"] not in rows:
            raise ToolError(f"原文行 {v['data']['id']} 所属剧情块不存在或已排除")
        rows[v["block"]].append(v["data"])
    return Source.from_data(ordered("block"), ordered("chapter"), ordered("speaker"), rows,
                            {k: v["data"] for k, v in live["extra"].items()})


def _row_snapshot(store, operations):
    """Read only blocks touched by a row edit and incoming continuation edges."""
    blocks = set()
    for op in operations:
        key = op.get("id")
        if not isinstance(key, str):
            raise ToolError("行 ID 必须是字符串")
        old = store.conn.execute("SELECT block FROM row WHERE id=?", (key,)).fetchone()
        if old:
            blocks.add(old[0])
        if isinstance(op.get("block"), str):
            blocks.add(op["block"])
        if op.get("op") == "exclude" or old and op.get("block", old[0]) != old[0]:
            blocks.update(r[0] for r in store.conn.execute(
                "SELECT block FROM row WHERE json_extract(data,'$.continuation_of')=? AND active=1", (key,)))
    objects = {k: {} for k in KINDS}
    for bid in blocks:
        block = store.conn.execute("SELECT * FROM block WHERE id=?", (bid,)).fetchone()
        if block:
            objects["block"][bid] = {"data": json.loads(block["data"]), "active": block["active"], "ord": block["ord"]}
        for r in store.conn.execute("SELECT * FROM row WHERE block=?", (bid,)):
            objects["row"][r["id"]] = {"data": json.loads(r["data"]), "active": r["active"], "ord": r["ord"], "block": bid}
    return objects


def _validate_rows(store, objects):
    from emt.validation.source import Source

    class Locations(dict):
        def get(self, key, default=None):
            if key not in self:
                row = store.conn.execute("SELECT block,ord FROM row WHERE id=? AND active=1", (key,)).fetchone()
                self[key] = tuple(row) if row else None
            value = super().get(key)
            return default if value is None else value

    locations = Locations({rid: None for rid in objects["row"]})
    blocks = {bid: v["data"] for bid, v in objects["block"].items() if v["active"]}
    rows = {bid: [] for bid in blocks}
    for v in sorted(objects["row"].values(), key=lambda v: v["ord"]):
        if v["active"]:
            if v["block"] not in blocks:
                raise ToolError("原文行所属剧情块不存在或已排除")
            rows[v["block"]].append(v["data"])
    speakers = {r[0] for r in store.conn.execute("SELECT id FROM speaker WHERE active=1")}
    # Only choices in edited blocks can acquire a dangling or moved row reference.
    extra = store.conn.execute("SELECT content FROM source_extra WHERE name='choices.jsonl' AND active=1").fetchone()
    choices, all_blocks = None, None
    if extra:
        choices = [c for line in extra[0].splitlines() if line.strip()
                   if (c := json.loads(line)).get("block") in blocks]
        all_blocks = {r[0]: {} for r in store.conn.execute("SELECT id FROM block WHERE active=1")}
    Source.validate_rows(blocks, rows, speakers, locations=locations, choices=choices, all_blocks=all_blocks, strict=True)


def _materialize(c, kind, key, value):
    d, active = value["data"], value["active"]
    if kind == "row":
        c.execute("INSERT INTO row(id,block,ord,type,speaker_id,text,translatable,data,active) VALUES (?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET block=excluded.block,ord=excluded.ord,type=excluded.type,"
                  "speaker_id=excluded.speaker_id,text=excluded.text,translatable=excluded.translatable,data=excluded.data,active=excluded.active",
                  (key, value["block"], value["ord"], d["type"], d.get("speaker_id"), d["text"], int(d.get("translatable", True)), dumps(d), active))
    elif kind == "block":
        c.execute("INSERT INTO block(id,ord,chapter,title,row_count,data,active) VALUES (?,?,?,?,0,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET ord=excluded.ord,chapter=excluded.chapter,title=excluded.title,data=excluded.data,active=excluded.active",
                  (key, value["ord"], d.get("chapter"), d.get("title"), dumps(d), active))
    elif kind == "chapter":
        c.execute("INSERT INTO chapter(id,ord,title,first_block,data,active) VALUES (?,?,?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET ord=excluded.ord,title=excluded.title,first_block=excluded.first_block,data=excluded.data,active=excluded.active",
                  (key, value["ord"], d.get("title"), d.get("first_block"), dumps(d), active))
    elif kind == "speaker":
        c.execute("INSERT INTO speaker(id,name,data,active) VALUES (?,?,?,?) "
                  "ON CONFLICT(id) DO UPDATE SET name=excluded.name,data=excluded.data,active=excluded.active",
                  (key, d.get("name"), dumps(d), active))
    else:
        c.execute("INSERT INTO source_extra(name,content,active) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET content=excluded.content,active=excluded.active",
                  (key, d, active))


def apply(store, operations, expected_version, actor="user", note="", expected_token=None):
    if type(expected_version) is not int or expected_version < 0:
        raise ToolError("expected_version 必须是当前原文增量版本（初始为 0）")
    if not isinstance(operations, list) or not operations or not isinstance(note, str) or not isinstance(actor, str) or not actor.strip():
        raise ToolError("operations 必须是非空数组，actor 不能为空，note 必须是字符串")
    with store.tx(actor, "source.patch", "source", {"operations": len(operations), "note": note}) as c:
        if expected_token is not None and expected_token != token(store):
            raise Conflict("当前剧本内容已变化，请重新读取")
        if expected_token is None and version(store) != expected_version:
            raise Conflict(f"原文增量已更新（当前 {version(store)}），请刷新后重试")
        local = all(isinstance(op, dict) and op.get("kind", "row") == "row" for op in operations)
        objects = _row_snapshot(store, operations) if local else _snapshot(store)
        original = deepcopy(objects)
        orders = _row_orders(objects["row"])
        changed, seen = [], set()
        for op in operations:
            if not isinstance(op, dict) or set(op) - {"kind", "id", "op", "data", "block", "after", "reverts"}:
                raise ToolError("增量项只能包含 kind、id、op、data、block、after、reverts")
            kind, key, action = op.get("kind", "row"), op.get("id"), op.get("op")
            if kind not in KINDS or not isinstance(key, str) or not key or action not in ("add", "replace", "exclude", "restore"):
                raise ToolError("增量项的 kind、id 或 op 无效")
            if (kind, key) in seen:
                raise ToolError("同一批次不能重复修改同一对象")
            seen.add((kind, key))
            before = objects[kind].get(key)
            if action == "add" and before is not None:
                raise ToolError(f"{kind}:{key} 已存在；排除过的对象应使用 restore")
            if action != "add" and before is None:
                raise ToolError(f"没有 {kind}:{key}")
            if action in ("replace", "exclude") and not before["active"]:
                raise ToolError(f"{kind}:{key} 已排除，请使用 restore")
            value = deepcopy(before) if before else {"active": 1}
            if action == "exclude":
                if "data" in op or "after" in op or "block" in op:
                    raise ToolError("exclude 不能同时修改正文或位置")
                value["active"] = 0
                if kind == "row" and key in orders[before["block"]]:
                    orders[before["block"]].remove(key)
                    _renumber(objects, orders[before["block"]])
            else:
                data = op.get("data", value.get("data"))
                if kind == "extra":
                    if key not in ("choices.jsonl", "images.jsonl", "graph.json") or not isinstance(data, str):
                        raise ToolError("extra 必须是 choices.jsonl、images.jsonl 或 graph.json 的字符串正文")
                elif not isinstance(data, dict) or data.get("id") != key:
                    raise ToolError("data 必须是包含相同 id 的完整对象")
                value.update(data=data, active=1)
                if kind == "row":
                    value["block"] = op.get("block", value.get("block"))
                    if not isinstance(value["block"], str) or value["block"] not in objects["block"] or not objects["block"][value["block"]]["active"]:
                        raise ToolError("行增量必须指定有效 block；新增块应排在本批次的行之前")
                    if before and before["active"] and before["block"] != value["block"]:
                        orders[before["block"]].remove(key)
                        _renumber(objects, orders[before["block"]])
                    neighbors = [k for k in orders[value["block"]] if k != key]
                    if "after" in op:
                        if op["after"] is not None and op["after"] not in neighbors:
                            raise ToolError("after 必须是同块的有效行 ID，或 null（块首）")
                        index = neighbors.index(op["after"]) + 1 if op["after"] else 0
                    elif before and before["block"] == value["block"]:
                        index = sum(objects["row"][r]["ord"] < before["ord"] for r in neighbors)
                    else:
                        index = len(neighbors)
                    neighbors.insert(index, key)
                    orders[value["block"]] = neighbors
                    objects[kind][key] = value
                    _renumber(objects, neighbors)
                elif kind in ("block", "chapter"):
                    order = data.get("order")
                    # A missing or non-integer order is reported by validation below.
                    value["ord"] = (order if type(order) is int else 0) if kind == "block" else value.get("ord", len(objects[kind]))
            objects[kind][key] = value
            if before != value:
                changed.append((kind, key, action, op.get("reverts")))
        _validate_rows(store, objects) if local else _validate(objects)
        if not changed:
            return {"version": version(store), "patches": [], "changed": 0}
        batch = c.execute("INSERT INTO source_batch(actor,note,at) VALUES (?,?,?)", (actor, note, now())).lastrowid
        ids = []
        for kind, key, action, reverts in changed:
            before, value = original[kind].get(key), objects[kind][key]
            parent = head(store, kind, key)
            patch = c.execute("INSERT INTO source_patch(batch,kind,key,op,before,data,parent,reverts) VALUES (?,?,?,?,?,?,?,?)",
                              (batch, kind, key, action, dumps(before) if before else None, dumps(value),
                               parent["id"] if parent else None, reverts)).lastrowid
            ids.append(patch)
        from emt.database import worklist
        added = {key for kind, key, op, _ in changed if kind == "block" and op == "add"}
        added.update(objects["row"][key]["block"] for kind, key, op, _ in changed if kind == "row" and op == "add")
        worklist.added_blocks(store, added, {b for b in added if objects["block"].get(b, {}).get("data", {}).get("edition")})
        for kind, key, op, _ in changed:
            if kind == "block" and op == "exclude":
                c.execute("DELETE FROM work_item WHERE key=? AND (kind IN ('reading','check-block') "
                          "OR (owner='' AND kind='synopsis'))", (key,))
        for kind in KINDS:
            for key, value in objects[kind].items():
                if original[kind].get(key) != value:
                    _materialize(c, kind, key, value)
        affected = {v["block"] for kind, key, _, _ in changed if kind == "row"
                    for v in (original["row"].get(key), objects["row"][key]) if v}
        for bid in affected:
            c.execute("UPDATE block SET row_count=(SELECT COUNT(*) FROM row WHERE row.block=block.id AND row.active=1) "
                      "WHERE id=? AND row_count<>(SELECT COUNT(*) FROM row WHERE row.block=block.id AND row.active=1)", (bid,))
        from emt.consistency.inputs import forget
        forget(store)
        from emt.database.dependencies import source_impacts
        source_impacts(store, batch, changed, original, objects)
        return {"version": batch, "patches": ids, "changed": len(ids)}


def history(store, row=None):
    sql, params = "SELECT p.*,b.actor,b.note,b.at FROM source_patch p JOIN source_batch b ON b.id=p.batch", []
    if row is not None:
        sql += " WHERE p.kind='row' AND p.key=?"
        params.append(row)
    return {"version": version(store), "patches": [{**dict(r), "before": json.loads(r["before"]) if r["before"] else None,
            "data": json.loads(r["data"])} for r in store.conn.execute(sql + " ORDER BY p.id", params)]}


def revert(store, patch_id, expected_version, actor="user", note="", expected_token=None):
    with locked(store.path):
        patch = store.conn.execute("SELECT * FROM source_patch WHERE id=?", (patch_id,)).fetchone()
        if not patch:
            raise ToolError("没有该增量")
        if head(store, patch["kind"], patch["key"])["id"] != patch_id:
            raise Conflict("该对象在此增量之后已有修改，不能直接撤销；请基于当前稿提交修订")
        old = json.loads(patch["before"]) if patch["before"] else None
        current = json.loads(patch["data"])
        action = ("replace" if current["active"] else "restore") if old and old["active"] else "exclude"
        op = {"kind": patch["kind"], "id": patch["key"], "op": action, "reverts": patch_id}
        if old and old["active"]:
            op["data"] = old["data"]
            if patch["kind"] == "row":
                op["block"] = old["block"]
                others = [r["id"] for r in store.rows(old["block"]) if r["id"] != patch["key"]]
                op["after"] = others[min(old["ord"], len(others)) - 1] if old["ord"] and others else None
        return apply(store, [op], expected_version, actor, note or f"撤销增量 {patch_id}", expected_token)


INHERITED = ("kind", "chapter", "route")


def inherit(data, first):
    """Edition block ``data`` taking its kind, chapter and route from ``first``, its first original block."""
    return {**{k: v for k, v in data.items() if k not in INHERITED}, **{k: first[k] for k in INHERITED if first.get(k) is not None}}


def import_source(store, source, actor="admin"):
    """Turn a full incoming script into minimal patches; keep the original input in source/."""
    expected = version(store)
    current = _snapshot(store)
    operations = []
    # Adapted edition blocks are not in the incoming script: they stay while their original blocks do.
    incoming_blocks = {b["id"] for b in source.blocks}
    kept = {k for k, v in current["block"].items()
            if v["active"] and v["data"].get("edition") and set(v["data"].get("derived_from") or []) <= incoming_blocks}
    inputs = {"chapter": source.chapters, "block": source.blocks, "speaker": source.speakers,
              "extra": [{"id": k, "content": v} for k, v in source.extras.items()]}
    for kind, items in inputs.items():
        incoming = {d["id"]: d["content"] if kind == "extra" else d for d in items}
        for key, data in incoming.items():
            old = current[kind].get(key)
            if old is None or not old["active"] or old["data"] != data:
                operations.append({"kind": kind, "id": key, "op": "add" if old is None else "restore" if not old["active"] else "replace", "data": data})
        operations += [{"kind": kind, "id": k, "op": "exclude"} for k, v in current[kind].items()
                       if v["active"] and k not in incoming and not (kind == "block" and k in kept)]
    # A kept edition block follows its first original's kind, chapter and route, and stops seeing excluded blocks.
    originals = {b["id"]: b for b in source.blocks}
    for key in sorted(kept):
        old = current["block"][key]["data"]
        first = originals.get((old.get("derived_from") or [None])[0], {})
        data = {**inherit(old, first), "visible": [v for v in old.get("visible") or [] if v in kept or v in incoming_blocks]}
        if data != old:
            operations.append({"kind": "block", "id": key, "op": "replace", "data": data})
    desired = {r["id"]: (b, r) for b, rows in source.rows.items() for r in rows}
    operations += [{"id": k, "op": "exclude"} for k, v in current["row"].items()
                   if v["active"] and k not in desired and v["block"] not in kept]
    orders = _row_orders(current["row"])
    for bid, rows in source.rows.items():
        order = [k for k in orders[bid] if k in desired and desired[k][0] == bid]
        previous = None
        for index, row in enumerate(rows):
            key = row["id"]
            old = current["row"].get(key)
            placed = index < len(order) and order[index] == key
            if old is None or not old["active"] or old["data"] != row or old["block"] != bid or not placed:
                operations.append({"id": key, "op": "add" if old is None else "restore" if not old["active"] else "replace",
                                   "data": row, "block": bid, "after": previous})
                if not placed:
                    if key in order:
                        order.remove(key)
                    order.insert(index, key)
            previous = key
    if operations:
        apply(store, operations, expected, actor, "导入剧本差异")
    return token(store)
