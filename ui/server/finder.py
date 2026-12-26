"""Search over every translatable line of the work: by speaker, by source or final text, by block and edition.

The index is one pass over the rows and the latest final texts (no consistency check, which costs seconds on a
whole work); the server keeps it per change sequence, so a query only filters it in memory. Consistency is shown
on the End page the results link to.
"""
import json
import re

from emt.database import translations
from emt.stages import common
from api import RequestError

LIMIT, MAX_LIMIT = 100, 500
FIELDS = ("all", "source", "text")
STATUSES = ("all", "missing", "present")


def index(store):
    """``{"language", "editions", "rows": [(id, block, edition, speakers, source, text)]}`` in play order;
    ``speakers`` is a tuple of display names (a mixed message's segments may add more than one)."""
    language = translations.language_of(store)
    speakers = store.speakers()
    finals = dict(store.conn.execute(
        "SELECT v.row, t.body FROM stage_record v JOIN text t ON t.id = v.text WHERE v.id IN "
        "(SELECT MAX(id) FROM stage_record WHERE language = ? AND phase = 'final' GROUP BY row)", (language,)))
    rows, editions = [], []
    for r in store.conn.execute(
            "SELECT r.id, r.block, r.data, json_extract(b.data, '$.edition') AS edition FROM row r "
            "JOIN block b ON b.id = r.block WHERE r.translatable AND r.active AND b.active ORDER BY b.ord, r.ord"):
        data = json.loads(r["data"])
        names = [common.speaker_name(speakers, data)]
        for segment in data.get("segments") or ():
            name = common.speaker_name(speakers, {"speaker_id": data.get("speaker_id"), **segment})
            if name not in names:
                names.append(name)
        if r["edition"] is not None and r["edition"] not in editions:
            editions.append(r["edition"])
        rows.append((r["id"], r["block"], r["edition"], tuple(names), data["text"], finals.get(r["id"])))
    return {"language": language, "editions": editions, "rows": rows}


def _matcher(text, regex):
    if not text:
        return None
    if regex:
        try:
            return re.compile(text, re.IGNORECASE).search
        except re.error as exc:
            raise RequestError(f"正则表达式无效：{exc}") from exc
    folded = text.casefold()
    return lambda value: folded in value.casefold()


def find(idx, q):
    """Filter the index. ``q``: ``q`` text, ``in`` all|source|text, ``regex`` 1, ``speaker`` display name,
    ``scope`` (absent: every block; ``original``: the original work; ``edition:<id>``: one adapted edition),
    ``block`` substring of the block id, ``status`` all|missing|present (final text), ``offset`` / ``limit``.
    ``speakers`` counts the lines matching every filter but the speaker, so a phrase shows who says it."""
    field, status = q.get("in", "all"), q.get("status", "all")
    if field not in FIELDS or status not in STATUSES:
        raise RequestError("检索参数无效")
    try:
        offset, limit = max(0, int(q.get("offset", 0))), max(1, min(int(q.get("limit", LIMIT)), MAX_LIMIT))
    except ValueError as exc:
        raise RequestError("offset / limit 必须是整数") from exc
    match = _matcher(q.get("q", ""), q.get("regex") == "1")
    speaker, block, scope = q.get("speaker") or None, q.get("block", ""), q.get("scope", "")
    if scope and scope != "original" and not scope.startswith("edition:"):
        raise RequestError("检索范围无效")
    edition = ... if not scope else None if scope == "original" else scope[len("edition:"):]
    counts, hits = {}, []
    for row in idx["rows"]:
        rid, bid, row_edition, names, source, text = row
        if edition is not ... and row_edition != edition:
            continue
        if block and block not in bid:
            continue
        if status != "all" and (text is None) == (status == "present"):
            continue
        if match and not ((field != "text" and match(source)) or (field != "source" and text is not None and match(text))):
            continue
        for name in names:
            counts[name] = counts.get(name, 0) + 1
        if speaker is None or speaker in names:
            hits.append(row)
    return {"total": len(hits), "offset": offset, "limit": limit, "editions": idx["editions"],
            "speakers": [{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))],
            "rows": [{"id": rid, "block": bid, "edition": e, "speakers": list(names), "source": source, "text": text}
                     for rid, bid, e, names, source, text in hits[offset:offset + limit]]}
