"""Outstanding work for readers, rule writers and the project coordinator."""
from emt.errors import Conflict, ToolError


def pending(store, owner):
    return [dict(r) for r in store.conn.execute(
        "SELECT kind,key,reason,ticket FROM work_item WHERE owner=? ORDER BY kind,key", (owner,))]


def list_text(items, *, limit=None):
    """Batch lines from one append without merging separate tickets or return reasons."""
    groups = {}
    for item in items:
        groups.setdefault((item["kind"], item["ticket"], item["reason"]), []).append(item["key"])
    lines = []
    for (kind, ticket, reason), keys in groups.items():
        scope = f"/{'、'.join(keys)}" if limit is None or len(keys) <= limit else f" {len(keys)} 项（status --all 展开）"
        lines.append(f"待办 {kind}{scope} (ticket {ticket})：{reason}")
    return lines


def queue(store, owner, kind, key, reason, *, keep_reason=False):
    # The enclosing write transaction will commit one event with this sequence.
    store.conn.execute(
        "INSERT INTO work_item(owner,kind,key,reason,ticket) VALUES (?,?,?,?,?) "
        "ON CONFLICT(owner,kind,key) DO UPDATE SET reason=CASE WHEN ? THEN work_item.reason ELSE excluded.reason END,"
        "ticket=excluded.ticket", (owner, kind, key, reason, store.latest_seq() + 1, keep_reason))


def finish(store, owner, kind, key):
    store.conn.execute("DELETE FROM work_item WHERE owner=? AND kind=? AND key=?", (owner, kind, key))


def remember_completion(store, reg):
    """Previously admitted work stays available while a new task is outstanding."""
    if store.conn.execute("SELECT 1 FROM work_admission WHERE harness=?", (reg["id"],)).fetchone():
        return
    from emt.knowledge.service import Harnesses
    if Harnesses(store).check(reg)[0]:
        store.conn.execute("INSERT INTO work_admission VALUES (?)", (reg["id"],))


def added_blocks(store, blocks, editions=frozenset()):
    """Called before materializing an append so admission sees the preceding checklist. Adapted ``editions``
    blocks reuse their originals' reading and rules and only need a synopsis."""
    if not blocks:
        return
    read = blocks - editions
    for reg in store.harnesses():
        stage = reg["stage"]
        if stage not in ("reading", "rules"):
            continue
        affected = read.intersection(reg["data"].get("scope", read))
        if affected:
            remember_completion(store, reg)
            for bid in sorted(affected):
                queue(store, reg["id"], "reading" if stage == "reading" else "check-block", bid, "追加原文", keep_reason=True)
    for bid in sorted(blocks):
        queue(store, "", "synopsis", bid, "改写新块：据新原文自写梗概（sources 为 []）" if bid in editions else "追加原文",
              keep_reason=True)


def reopen_artifact(store, record, reason, actor):
    with store.tx(actor, "work.reopen", str(record), {"reason": reason}):
        row = store.conn.execute("SELECT harness,kind,key,stage FROM artifact WHERE id=?", (record,)).fetchone()
        allowed = {"reading": ("reading", "world"), "rules": ("consistency", "style")}
        if row is None or row["kind"] not in allowed.get(row["stage"], ()):
            raise ToolError("须指定阅读或规则阶段的提交记录")
        owner, kind, key = row["harness"], row["kind"], row["key"]
        latest = store.conn.execute("SELECT MAX(id) FROM artifact WHERE harness=? AND kind=? AND key=?",
                                    (owner, kind, key)).fetchone()[0]
        if latest != record:
            raise Conflict("已有新提交，请核对最新记录")
        remember_completion(store, store.harness(owner))
        queue(store, owner, kind, key, reason)
        return {"harness": owner, "kind": kind, "key": key, "pending": True}
