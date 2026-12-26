"""Content equality on effective input paths. Record IDs are never freshness tests."""
from contextlib import ExitStack
from contextvars import ContextVar
import json
from functools import wraps
from emt.consistency.hashes import signature as value_signature, scoped as hash_scoped

from emt.errors import ToolError
from emt.serialization import dumps
MISSING = object()
NEAR_BLOCKS = 3
NEAR_ROWS = 32
NEAR_CHARS = 1600  # source characters, independent of drafts, decisions and display substitutions
SYNOPSIS_BLOCKS = 10
_STORE = ContextVar("emt_operation_store", default=None)  # the store of the running operation


def cached(function):
    """One fresh read cache per public operation, shared only by its nested calls."""
    @wraps(function)
    def run(store, *args, **kwargs):
        if hasattr(store, "_input_cache"):
            return function(store, *args, **kwargs)
        return operation(store, function, store, *args, **kwargs)
    return run


class Reads(dict):
    """An operation's cached reads. One rule drops them (``drop``): a write in this process drops them all
    (``forget``); a verdict pass drops them unless all were read at its event sequence (``refresh``), since
    another session may have committed after they were read."""

    def __init__(self):
        super().__init__()
        self.seq = None  # event sequence the cached reads started from (None: nothing read yet)
        self.drops = 0
        self.pending_verdicts = []

    def start(self, store):
        if self.seq is None:
            self.seq = store.latest_seq()

    def drop(self, seq=None):
        self.clear()
        self.pending_verdicts.clear()
        self.seq = seq
        self.drops += 1


def operation(store, function, *args, **kwargs):
    """Run ``function(*args, **kwargs)`` as one operation: its reads share one read cache, dropped when
    it writes (``forget``)."""
    from emt.consistency import status
    with ExitStack() as stack:
        stack.callback(_STORE.reset, _STORE.set(store))
        own = not hasattr(store, "_input_cache")
        if own:
            store._input_cache = Reads()
            stack.callback(delattr, store, "_input_cache")
        result = hash_scoped(lambda: function(*args, **kwargs))()
        if own:
            status.flush(store)
        return result


def forget(store=None):
    """Drop memoized reads after a write inside the operation (default: the running operation's store)."""
    store = store if store is not None else _STORE.get()
    cache = getattr(store, "_input_cache", None)
    if cache is not None:
        cache.drop()


def refresh(store, seq, force=False):
    """Drop the operation's cached reads unless all were made at event sequence ``seq`` (``force``: always).
    Reads cached afterwards are at least as new."""
    cache = getattr(store, "_input_cache", None)
    if cache is not None and (force or cache.seq != seq):
        cache.drop(seq)


def memo(store, key, build):
    cache = getattr(store, "_input_cache", None)
    if cache is None:
        return build()
    if key not in cache:
        cache.start(store)
        drops = cache.drops
        value = build()
        if cache.drops != drops:
            return value  # the cache was dropped while building: the value may rest on the dropped reads
        cache[key] = value
    return cache[key]


def pointer(value, path=""):
    if not path:
        return value
    if not isinstance(path, str) or not path.startswith("/"):
        raise ToolError("path 必须是 JSON Pointer，例如 /body")
    try:
        for part in path[1:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(value,list):
                if not part.isdigit():
                    return MISSING
                value=value[int(part)]
            else:
                value=value[part]
        return value
    except (KeyError, IndexError, ValueError, TypeError):
        return MISSING


def source_value(store, row):
    def build():
        r = store.conn.execute("SELECT data,block FROM row WHERE id=? AND active", (row,)).fetchone()
        return {"data": json.loads(r["data"]), "block": r["block"]} if r else None
    return memo(store, ("source", row), build)


def prefetch_sources(store, rows):
    """Read many rows' sources in one query into the operation's cache."""
    cache = getattr(store, "_input_cache", None)
    if cache is None:
        return
    wanted = list(dict.fromkeys(r for r in rows if ("source", r) not in cache))
    if wanted:
        cache.start(store)
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        found = {r["id"]: {"data": json.loads(r["data"]), "block": r["block"]} for r in store.conn.execute(
            f"SELECT id,data,block FROM row WHERE active AND id IN ({','.join('?' * len(chunk))})", chunk)}
        for row in chunk:
            cache[("source", row)] = found.get(row)


def source_signature(store, row):
    def build():
        value = source_value(store, row)
        return value_signature(value) if value is not None else None
    return memo(store, ("source_signature", row), build)


def knowledge_value(item):
    if item is None or item.get("deleted"):
        return None
    return item["data"] if item.get("body") is None else {**item["data"], "body": item["body"]}


# What a selection reads of each input: only these fields enter its hash.

def term_value(data):
    return {k: sorted(v) if k in ("aliases", "avoid") and isinstance(v, list) else v for k, v in data.items()}


def rule_value(data, row):
    from emt.database.dependencies import binding_value
    binding = binding_value(data, row)
    return {"binding": binding} if binding else {
        k: v for k, v in data.items() if k not in ("sources", "supersedes", "refs", "applies_to", "visibility")}


def knowledge_rows(data):
    """Row ids a knowledge entry cites (refs and members)."""
    if not isinstance(data, dict):
        return set()
    return (set(data.get("refs", [])) | {m.get("id") for m in data.get("members", []) if isinstance(m, dict)}) - {None}


def row_speakers(row):
    """The row's speaker and its segments' speakers."""
    speaker = row.get("speaker_id")
    return {speaker} | {segment.get("speaker_id", speaker) for segment in row.get("segments", [])}


def block_data(store, bid):
    cache = getattr(store, "_input_cache", None)
    if cache is not None and "source_blocks" in cache:
        return memo(store, "source_blocks_by_id", lambda: {b["id"]: b for b in cache["source_blocks"]}).get(bid)
    return memo(store, ("block", bid), lambda: store.block(bid))


def visible_parents(store, bid):
    """The blocks directly before ``bid`` in the visibility DAG: its ``visible`` set without the blocks that
    are themselves visible from another of them. ``visible`` is closed and lists only earlier blocks."""
    def build():
        blocks = memo(store, "source_blocks", store.blocks)
        order = memo(store, "source_block_order", lambda: {b["id"]: i for i, b in enumerate(blocks)})
        seen = [b for b in (block_data(store, bid) or {}).get("visible") or [] if b in order]
        covered, parents = set(), []
        for before in sorted(seen, key=order.__getitem__, reverse=True):
            if before not in covered:
                parents.append(before)
                covered.update((block_data(store, before) or {}).get("visible") or [])
        return parents
    return memo(store, ("visible_parents", bid), build)


def nearest_history(store, block, candidates, limit):
    """Return up to limit eligible predecessors in story order, preferring shortest DAG distance."""
    if len(candidates) <= limit:
        return candidates
    position = {b: i for i, b in enumerate(candidates)}
    picked, level, reached = [], [block], {block}
    while level and len(picked) < limit:
        level = {parent for current in level for parent in visible_parents(store, current)} - reached
        reached.update(level)
        # At equal distance, the blocks read most recently come first.
        picked += sorted(level.intersection(position), key=position.__getitem__, reverse=True)
    return sorted(picked[:limit], key=position.__getitem__)


def _near_rows(store, blocks):
    """Newest contiguous suffix of whole messages. Never cut inside a mixed or multiline row."""
    near = {}
    remaining, chars = NEAR_ROWS, NEAR_CHARS
    for bid in reversed(blocks):
        count = block_data(store, bid)["row_count"]
        if not count:
            continue
        tail = store.rows(bid, offset=max(0, count - remaining), limit=remaining)
        take = 0
        for row in reversed(tail):
            size = len(row["text"])
            if size > chars:
                break
            take += 1
            chars -= size
        if take:
            near[bid] = tail[-take:]
            remaining -= take
        if take < count or not remaining or not chars:
            break
    return dict(reversed(near.items()))


def packet_context(store, block, earlier):
    """The exact permitted source rows and summary ids used by both dispatch and freshness checks.
    Partially shown blocks are also eligible for a synopsis, so the start of a long scene isn't lost."""
    candidates = tuple(earlier[-NEAR_BLOCKS:])
    near = memo(store, ("near_rows", candidates), lambda: _near_rows(store, candidates))
    complete = {b for b, rows in near.items() if len(rows) == block_data(store, b)["row_count"]}
    return near, nearest_history(store, block, [b for b in earlier if b not in complete], SYNOPSIS_BLOCKS)


def with_origins(store, blocks):
    """These blocks and the original blocks the edition blocks among them were adapted from."""
    found = set(blocks)
    for bid in list(found):
        found.update((block_data(store, bid) or {}).get("derived_from") or [])
    return found


def origins(store, row, block):
    """(rows, blocks) of the original an edition row was adapted from; empty for a row of the original work."""
    return origin_rows(store, row, block), set(block.get("derived_from") or [])


def origin_rows(store, row, block):
    """Original rows an edition row stands for: its ``derived_from``, else every row of its block's originals."""
    originals = block.get("derived_from") or []
    if not originals:
        return set()
    if row.get("derived_from"):
        return set(row["derived_from"])
    return memo(store, ("origin_rows", block["id"]), lambda: {r["id"] for b in originals for r in store.rows(b)})


def matches(scope, row, block, tags, origins=(set(), set())):
    """Explicit applicability. Unscoped reference documents are not global instructions. ``origins`` are the
    (rows, blocks) of the original an edition row was adapted from: row and block scopes match them too."""
    if not isinstance(scope, dict):
        return False
    if scope.get("global") is True:
        return True
    conditions = []
    for name, actual, also in (("rows", row["id"], origins[0]), ("blocks", block["id"], origins[1]),
                               ("routes", block.get("route"), ())):
        if name in scope:
            conditions.append(actual in scope[name] or bool(set(also) & set(scope[name])))
    if "speakers" in scope:
        conditions.append(bool(row_speakers(row) & set(scope["speakers"])))
    if "tags" in scope:
        conditions.append(bool(set(scope["tags"]) & set(tags)))
    if "match" in scope:
        conditions.append(isinstance(scope["match"], str) and scope["match"] in row["text"])
    return bool(conditions) and all(conditions)


def knowledge_consistent(store,key):
    from emt.database.dependencies import stale
    def check():
        item = store.knowledge_item(key)
        return bool(item and not stale(store, f"knowledge:{key}", item["rev"]))
    return memo(store, ("knowledge_consistent", key), check)


def effective_row(store, row):
    from emt.documents.catalog import speaker_assignments
    assignments = speaker_assignments(store)
    return {**row, "speaker_id": assignments[row["id"]]} if row["id"] in assignments else row


def row_tags(store, row, block):
    from emt.documents import guides
    definitions = guides.tagdefs(store)
    bid = block["id"]
    tags = guides.block_tags(store, bid)
    positions = memo(store, ("tag_positions", bid), lambda: guides.tag_entry(store, bid).get("rows", {}))
    speakers = row_speakers(row)
    return [tag for tag in tags if (not positions.get(tag) or row["id"] in positions[tag]) and
            (definitions[tag].get("kind") != "character" or speakers & set(definitions[tag].get("speakers", [])))]


def _harness_block_inputs(store, reg, block, seen, language):
    """(inputs, upstream) all rows in this channel and block share: the surrounding text, summaries and draft,
    and the records among them that must themselves be consistent."""
    from emt.knowledge import view as knowledge_view
    stage = reg["stage"]
    context, summaries = {}, []
    inputs, upstream = {}, []
    if stage == "translate":
        earlier = [b["id"] for b in memo(store, "source_blocks", store.blocks) if b["id"] in seen and b["id"] != block]
        near, summaries = packet_context(store, block, earlier)
        for bid, rows in near.items():
            # Different horizons can include different suffixes of the same predecessor.
            context[bid] = memo(store, ("context_tail", bid, len(rows)), lambda: value_signature(rows))
    context[block] = memo(store, ("context_signature", block), lambda: value_signature(block_rows(store, block)))
    inputs["context"] = context
    if reg["data"].get("role") == "normalize":
        from emt.workflows.plans import normalizer_channel
        summaries = [block]
        channel = normalizer_channel(store.config_item(f"rewrite:{stage}"), reg["id"], block)
        if channel:
            draft = store.current_block_text(block, f"draft:{channel['id']}", language)
            inputs["draft"] = draft["body"] if draft else None
            upstream.append(("text", draft["id"]) if draft else ("missing", "draft"))
    if summaries:
        items = knowledge_view.live(store, "synopsis")
        inputs["synopsis"] = {bid: items[bid]["data"].get("summary") if bid in items else None for bid in summaries}
        upstream += [("knowledge", f"synopsis:{bid}") for bid in summaries if bid in items]
    return inputs, upstream


@cached
def effective(store, row_id, language, stage="initial", harness=None):
    """The content of the database inputs that apply to a row, including newly applicable knowledge. User
    files (meta, guides), prompts and management configuration are not inputs."""
    return _selection(store, row_id, language, stage, harness)[0]


def selection_consistent(store, row_id, language, stage, harness=None):
    """Whether every record the row's inputs were taken from (terms, rules, summaries, draft) is consistent."""
    return all(_upstream_consistent(store, kind, key) for kind, key in _selection(store, row_id, language, stage, harness)[1])


def _upstream_consistent(store, kind, key):
    from emt.database.dependencies import stale
    if kind == "knowledge":
        return knowledge_consistent(store, key)
    if kind == "text":
        return not stale(store, f"text:{key}", 1)
    return False  # a required input is missing


def _selection(store, row_id, language, stage, harness):
    return memo(store, ("selection_parts", row_id, language, stage, harness),
                lambda: _resolve(store, row_id, language, stage, harness))


def _resolve(store, row_id, language, stage, harness):
    """(content, upstream records) of a row's inputs; (None, []) when the row is not active."""
    from emt.documents import guides
    from emt.knowledge import view as knowledge_view
    from emt.database.dependencies import binding_value
    source = source_value(store, row_id)
    if source is None:
        return None, []
    row = effective_row(store, source["data"])
    block = block_data(store, source["block"])
    if block is None:
        return None, []
    speaker = row.get("speaker_id")
    tags = row_tags(store, row, block)
    seen = set(block.get("visible") or []) | {block["id"]}
    # An edition block knows what its originals' readers know; its context stays within the edition.
    knowing = memo(store, ("knowing", block["id"]), lambda: with_origins(store, seen))
    reg = memo(store, ("selection_harness", harness), lambda: store.harness(harness)) if harness else None
    if reg and reg["stage"] == "translate":
        from emt.workflows.loop import Loop
        loop = memo(store, "selection_translate_loop", lambda: Loop(store))
        if loop.configured and loop.channel(harness) is not None:
            seen = set(loop.horizon(harness, block["id"]))
            knowing = loop.knowing(harness, block["id"])
    lineage = origins(store, row, block)
    def items(prefix):
        return memo(store, ("selection_items", prefix),
                    lambda: {name: item["data"] for name, item in knowledge_view.live(store, prefix).items()})
    result = {"source": source, "language": language, "terms": {}, "rules": {}}
    result["speaker"] = memo(store, "speakers", store.speakers).get(speaker)
    from emt.database.translations import language_of
    target = language_of(store)
    def terms_for_lang():
        return [(key, term["source"], term_value(term)) for key, term in items("term").items()
                if language == term.get("language", target) and term.get("source")]
    text = row["text"]
    for key, word, value in memo(store, ("terms_by_lang", language), terms_for_lang):
        if word in text:
            result["terms"][key] = value
    def rule_index():
        by_row, global_rules, scoped_rules = {}, [], []
        for key, rule in items("rule").items():
            if rule.get("status") != "adopted":
                continue
            for rid in knowledge_rows(rule):
                by_row.setdefault(rid, []).append(key)
            if rule.get("scope") == "全作" or (isinstance(rule.get("applies_to"), dict) and rule["applies_to"].get("global") is True):
                global_rules.append(key)
            elif rule.get("applies_to"):
                scoped_rules.append(key)
        return by_row, global_rules, scoped_rules
    by_row, global_rules, scoped_rules = memo(store, "rule_index", rule_index)
    # An edition row is bound through the original rows it stands for.
    members = {row_id, *lineage[0]}
    direct = {key for rid in members for key in by_row.get(rid, [])}
    rules_map = items("rule")
    for key in sorted(direct | set(global_rules) | set(scoped_rules)):
        rule = rules_map[key]
        applies = (key in direct or rule.get("scope") == "全作"
                   or matches(rule.get("applies_to"), row, block, tags, lineage))
        if not applies or not knowledge_view.visible(rule, knowing):
            continue
        if binding_value(rule, members) and (guides.binding_ignored(store, block["id"]) or
                                             language != (rule.get("target") or {}).get("language", target)):
            continue
        result["rules"][key] = rule_value(rule, members)
    upstream = [("knowledge", f"{prefix}:{key}") for prefix, part in (("term", "terms"), ("rule", "rules"))
                for key in result[part]]
    if reg:
        shared, block_upstream = memo(store, ("harness_block_inputs", harness, block["id"], language),
                                      lambda: _harness_block_inputs(store, reg, block["id"], seen, language))
        result.update(shared)
        upstream += block_upstream
    return result, upstream


def selection_key(row, language, stage, harness=None):
    return dumps({"row": row, "language": language, "stage": stage, "harness": harness})


def block_rows(store, block):
    """Shared read-only source rows within one operation."""
    return memo(store, ("block_rows", block), lambda: store.rows(block))


def node_value(store, kind, key, path=""):
    from emt.database.translations import language_of
    if kind == "source":
        value = source_value(store, key)
    elif kind == "knowledge":
        value = knowledge_value(memo(store, ("knowledge_item", key), lambda: store.knowledge_item(key)))
    elif kind == "block":
        block = block_data(store, key)
        value = {"block": {k: v for k, v in block.items() if k not in ("row_count", "order", "entry")},
                 "rows": block_rows(store, key)} if block else None
    elif kind == "selection":
        spec = json.loads(key)
        value = _selection(store, spec["row"], spec["language"], spec["stage"], spec.get("harness"))[0]
    elif kind == "compose":
        value = _compose(store, key)[0]
    elif kind == "binding":
        from emt.database.dependencies import binding_parts, binding_value
        rule, row, language = binding_parts(key)
        item = memo(store, ("knowledge_item", rule), lambda: store.knowledge_item(rule))
        if item and item["data"].get("status") == "adopted":
            target = (item["data"].get("target") or {}).get("language", language_of(store))
            if language == target:
                source = source_value(store, row)
                block = block_data(store, source["block"]) if source else None
                members = {row, *origin_rows(store, source["data"], block)} if source and block else {row}
                value = binding_value(item["data"], members)
            else:
                value = None
        else:
            value = None
    else:
        raise ToolError("未知输入种类")
    return pointer(value, path) if value is not None else MISSING


def _compose(store, key):
    """(content, consistent) of a rewrite's inputs: the block source, each channel's prose and the rows'
    selections; consistent when every channel covers the block with consistent texts."""
    def build():
        from emt.database.translations import language_of
        from emt.database.records import local_decisions
        from emt.stages.rewrite import Plan, compose_sources, prose
        spec = json.loads(key)
        channel = Plan(store, spec["stage"]).channel(spec["channel"], spec["block"])
        texts, upstream = compose_sources(store, spec["block"], channel["sources"])
        rows = block_rows(store, spec["block"])
        prefetch_sources(store, (r["id"] for r in rows))
        language = language_of(store)
        value = {"source": input_signature(store, "block", spec["block"]),
                 "sources": {hid: prose(store, f"channel:{hid}", spec["block"], texts=texts[hid])
                             for hid in channel["sources"]},
                 "inputs": {r["id"]: input_signature(store, "selection", selection_key(
                     r["id"], language, spec["stage"], channel.get("rewrite"))) for r in rows}}
        if decisions := local_decisions(store, spec["block"]):
            value["local_decisions"] = decisions
        return value, not upstream["missing"] and not upstream["stale"]
    return memo(store, ("compose_parts", key), build)


def compose_consistent(store, key):
    return _compose(store, key)[1]


def input_signature(store, kind, key, path=""):
    if kind == "source" and not path:
        return source_signature(store, key)
    value = node_value(store, kind, key, path)
    return value_signature(value) if value is not MISSING else None


