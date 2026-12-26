"""Exact input references and incremental review/discovery work."""
import json

from emt.errors import ToolError, Conflict
from emt.serialization import dumps, digest, now


def binding_value(data, row):
    """Only this member (or these members: an edition row's originals) and the rule's wording/policy, not
    other members' growth."""
    rows = {row} if isinstance(row, str) else set(row)
    members = [m for m in data.get("members", []) if m.get("id") in rows]
    if not members or (data.get("target") or {}).get("status") != "binding":
        return None
    policy = {k: data.get(k) for k in ("type", "status", "scope", "note", "visibility", "guard", "target")}
    return digest(dumps(policy), dumps(members))


def binding_parts(key):
    try:
        parts = json.loads(key)
    except (ValueError, TypeError):
        parts = None
    if not isinstance(parts, list) or len(parts) != 3 or not all(isinstance(v, str) for v in parts):
        raise ToolError("binding 依赖键必须是 [规则键, 行ID, 目标语言] 的 JSON 字符串")
    return parts


def register(store, owner, revision, inputs):
    if not isinstance(inputs, list):
        raise ToolError("dependencies 必须是数组")
    seen = set()
    for item in inputs:
        if not isinstance(item, dict) or set(item) - {"kind", "key", "path", "signature"} or not isinstance(item.get("key"), str):
            raise ToolError("依赖必须为 {kind,key,path?,signature?}")
        kind, key, path = item.get("kind"), item["key"], item.get("path", "")
        if owner.startswith("knowledge:") and kind in ("selection","compose"):
            raise ToolError("知识依赖必须指向明确条目，不能依赖包含自身的输入集合")
        current = input_signature(store, kind, key, path)
        if current is None:
            raise ToolError(f"依赖 {kind}:{key}{path} 不存在")
        if item.get("signature", current) != current:
            raise Conflict(f"依赖 {kind}:{key}{path} 的内容已变化")
        if kind == "knowledge" and owner.startswith("knowledge:"):
            visited = set()
            def reaches(target):
                if f"knowledge:{target}" == owner:
                    return True
                if target in visited:
                    return False
                visited.add(target)
                item = store.knowledge_item(target)
                return bool(item and any(reaches(r[0]) for r in store.conn.execute(
                    "SELECT key FROM dependency WHERE owner=? AND revision=? AND kind='knowledge'",
                    (f"knowledge:{target}", str(item["rev"])))))
            if reaches(key):
                raise ToolError("知识依赖不能形成循环")
        if (kind,key,path) in seen:
            raise ToolError("依赖不能重复")
        seen.add((kind,key,path))
        store.conn.execute("INSERT INTO dependency(owner,revision,kind,key,path,ref) VALUES (?,?,?,?,?,?)",
                           (owner,str(revision),kind,key,path,current))


from emt.consistency.inputs import cached, input_signature
from emt.validation import knowledge as knowledge_validation


@cached
def stale(store, owner, revision, seen=None):
    """The recorded inputs of ``owner``/``revision`` whose content changed (empty: consistent)."""
    from emt.consistency import status
    return status.bad(store, owner, revision, lambda: _changed(store, owner, revision, seen))


def _changed(store, owner, revision, seen):
    seen = set(seen or ())
    if (owner,str(revision)) in seen:
        return [{"kind":"cycle","key":owner}]
    seen.add((owner,str(revision)))
    result = []
    for r in store.conn.execute("SELECT kind,key,path,ref FROM dependency WHERE owner=? AND revision=?", (owner,str(revision))):
        changed = input_signature(store, r["kind"], r["key"], r["path"]) != r["ref"]
        # Equal content is not enough: the records the inputs were taken from must be consistent themselves.
        if not changed and r["kind"] == "selection":
            from emt.consistency.inputs import selection_consistent
            spec = json.loads(r["key"])
            changed = not selection_consistent(store, spec["row"], spec["language"], spec["stage"], spec.get("harness"))
        if not changed and r["kind"] == "compose":
            from emt.consistency.inputs import compose_consistent
            changed = not compose_consistent(store, r["key"])
        if not changed and r["kind"] == "knowledge":
            item = store.knowledge_item(r["key"])
            changed = item is None or bool(stale(store,f"knowledge:{r['key']}",item["rev"],seen))
        if changed:
            result.append(dict(r))
    return result


def text_input_specs(store, row, extra=None, language=None, stage="initial", harness=None):
    from emt.database.translations import language_of
    from emt.consistency.inputs import selection_key
    inputs = [
        {"kind":"source","key":row},
        {"kind":"selection","key":selection_key(row,language_of(store,language),stage,harness)},
    ]
    for item in extra or []:
        if not isinstance(item,dict) or not isinstance(item.get("key"),str) or item.get("kind") not in ("source","knowledge","binding","block"):
            raise ToolError("依赖必须为 {kind,key,path?,signature?}")
        inputs.append(item)
    return inputs


def same_inputs(store, tid, specs):
    saved = {(r["kind"],r["key"],r["path"],r["ref"]) for r in store.conn.execute(
        "SELECT kind,key,path,ref FROM dependency WHERE owner=? AND revision='1'", (f"text:{tid}",))}
    wanted = {(r["kind"],r["key"],r.get("path",""),input_signature(store,r["kind"],r["key"],r.get("path",""))) for r in specs}
    return saved == wanted


def add_impact(store, batch, kind, key, reason, data=None):
    return store.conn.execute("INSERT INTO impact(batch,kind,key,reason,data,at) VALUES (?,?,?,?,?,?)",
                               (batch, kind, key, reason, dumps(data or {}), now())).lastrowid


@cached
def source_impacts(store, batch, changed, old, new):
    # Adapted edition blocks (stage 8), before or after the change, queue no reading or evidence review.
    editions = {bid for c in (old, new) for bid, v in c["block"].items() if (v.get("data") or {}).get("edition")}
    rows = {k for kind, k, *_ in changed if kind == "row"
            if not any(v["block"] in editions for c in (old, new) if (v := c["row"].get(k)))}
    block_rows = {}
    for r in rows:
        for collection in (old, new):
            if v := collection["row"].get(r):
                block_rows.setdefault(v["block"], set()).add(r)
    blocks = set(block_rows) | {k for kind, k, *_ in changed if kind == "block" and k not in editions}
    queued = set()
    def add(kind, key, reason, data=None):
        if (kind, key) not in queued:
            queued.add((kind, key))
            add_impact(store, batch, kind, key, reason, data)
    for block in sorted(blocks):
        add("reading", block, "剧本范围发生变化，需要增量阅读与 world 发现", {"rows": sorted(block_rows.get(block, ()))})
    live_items = {item["key"]: item for prefix in ("world:", "rule:", "synopsis:") for item in store.knowledge_items(prefix)}
    from emt.consistency.inputs import knowledge_rows
    cited_keys = set()
    tracked = {(r[0], r[1]) for r in store.conn.execute(
        "SELECT DISTINCT owner,revision FROM dependency WHERE owner >= 'knowledge:world:' AND owner < 'knowledge:world;'")}
    untracked = []
    for key, item in live_items.items():
        data = item["data"]
        refs = knowledge_rows(data)
        if key.startswith("world:") and (f"knowledge:{key}", str(item["rev"])) not in tracked:
            untracked.append(key)
        if refs & rows:
            cited_keys.add(key)
            add("binding" if key.startswith("rule:") else "knowledge", key, "证据或成员原文已变化；保留旧结论等待复核",
                {"revision": item["rev"], "rows": sorted(refs & rows)})
        if key.startswith("rule:") and (data.get("target") or {}).get("status") == "binding":
            quotes = {m.get("quote") for m in data.get("members", []) if isinstance(m, dict) and m.get("quote")}
            candidates = [r for r in rows - refs if new["row"][r]["active"] and any(q in new["row"][r]["data"]["text"] for q in quotes)]
            if candidates:
                add("binding.discovery", key, "发现可能属于既有 binding 的新成员；尚未自动采纳", {"rows": sorted(candidates), "revision": item["rev"]})
    # Follow indexed source edges for explicit dependencies not already covered by cited refs above.
    extra_cache = {}
    for rid in rows:
        for dep in store.conn.execute(
                "SELECT DISTINCT owner,revision FROM dependency WHERE kind='source' AND key=? AND owner >= 'knowledge:' AND owner < 'knowledge;'",
                (rid,)):
            k = dep["owner"][10:]
            if k in cited_keys:
                continue
            item = live_items.get(k)
            if item is None and k not in extra_cache:
                extra_cache[k] = store.knowledge_item(k)
            item = item or extra_cache.get(k)
            if item and str(item["rev"]) == dep["revision"]:
                add("dependency", dep["owner"], "原文证据变化，需要核对", {"record": dep["revision"], "rows": [rid]})
    if any(kind in ("extra", "chapter") for kind, *_ in changed):
        add("context", "project", "章节或分支资料变化，需要复核可见性和上下文依赖")
    if untracked and (blocks or rows):
        add("knowledge.discovery", "world", "既有 world 缺少精确依赖；增量阅读时需核对相关结论，不能自动认定不受影响",
            {"blocks": sorted(blocks), "untracked": untracked})


def knowledge_impacts(store,key,revision):
    # One indexed notification per dependent knowledge object. Translation verdicts follow
    # from the event table (consistency.status), not from eagerly visiting every sentence here.
    owners = store.conn.execute(
        "SELECT DISTINCT owner,revision FROM dependency WHERE kind='knowledge' AND key=? "
        "AND owner >= 'knowledge:' AND owner < 'knowledge;'", (key,)).fetchall()
    for dep in owners:
        item = store.knowledge_item(dep["owner"][10:])
        if item and str(item["rev"]) == dep["revision"]:
            add_impact(store, None, "dependency", dep["owner"], "相关知识内容变化", {"key": key, "record": revision})


def impacts(store):
    latest = {r["impact"]: dict(r) for r in store.conn.execute(
        "SELECT * FROM impact_resolution WHERE id IN (SELECT MAX(id) FROM impact_resolution GROUP BY impact)")}
    return [{**dict(r), "data": json.loads(r["data"]), "status": latest[r["id"]]["status"] if r["id"] in latest else "pending",
             "resolution": latest.get(r["id"])} for r in store.conn.execute("SELECT * FROM impact ORDER BY id")]


def resolve(store, iid, expected_version, note, actor="user", *, expected_token=None):
    from emt.database.source_delta import version, token
    if not isinstance(note, str) or not note.strip():
        raise ToolError("复核完成须填写 note")
    with store.tx(actor, "impact.resolve", str(iid)) as c:
        if (expected_token != token(store) if expected_token is not None else
                type(expected_version) is not int or expected_version != version(store)):
            raise Conflict("原文已变化，请重新核对增量影响")
        if not c.execute("SELECT 1 FROM impact WHERE id=?", (iid,)).fetchone():
            raise ToolError("没有该复核任务")
        c.execute("INSERT INTO impact_resolution(impact,status,note,actor,at) VALUES (?,'reviewed',?,?,?)",
                  (iid, note, actor, now()))
    return {"id": iid, "status": "reviewed"}


def apply_knowledge(store,key,data,expected,inputs=None,body=None,deleted=False,actor="user"):
    from types import SimpleNamespace
    from emt.database.project_lock import locked
    from emt.documents import files as assets
    if not isinstance(key,str) or ":" not in key or not isinstance(expected,str) or type(deleted) is not bool:
        raise ToolError("key、expected 或 deleted 无效；新条目的 expected 为 missing")
    if key.split(":",1)[0] in (*assets.CONFIG_KINDS, "meta", "guide", "tagdef"):
        raise ToolError("此对象只能在外部文件维护，数据库不接管正文或元数据")
    if not deleted and not isinstance(data,dict):
        raise ToolError("data 必须是对象")
    if inputs is None and not deleted:
        inputs=[]  # an apply always records a revision; it rests on the rows it cites (``put_knowledge``)
    with locked(store.path):
        if not deleted:
            problems=knowledge_validation.validate_entry(SimpleNamespace(store=store),key,data)
            if problems:
                raise ToolError("\n".join(problems))
        record=store.put_knowledge(key,body,data or {},deleted=deleted,actor=actor,expected_value=expected,dependencies=inputs)
    return {"key":key,"token":input_signature(store,"knowledge",key) if not deleted else "missing",
            "consistent":not deleted and not bool(stale(store,f"knowledge:{key}",record))}
