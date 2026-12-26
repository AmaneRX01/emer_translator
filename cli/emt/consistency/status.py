"""Consistency verdicts, dropped by what writes touch. A disposable index, never a data owner.

Records keep the input hashes they were produced from. A verdict says which of a record's inputs no longer
hash to those values; it is computed on first read and kept in ``project.status.db``. Before reading
verdicts, an operation brings the index up to the latest event: every write since the last pass marks rows
suspect (``affected``), and the verdicts of records on those rows (block texts of their blocks, every
knowledge verdict) are dropped and recomputed when next read. When the target language, the tag definitions or the rewrite
routing select differently, every verdict is dropped. Losing the file only costs recomputation.
"""
from functools import cached_property
import json
from pathlib import Path
import sqlite3

from emt.consistency.inputs import memo, refresh
from emt.database.store import ORIGINAL_BLOCK

FORMAT = "8"
SCHEMA = """
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS verdict(owner TEXT NOT NULL, record TEXT NOT NULL, row TEXT, block TEXT, bad TEXT NOT NULL,
        PRIMARY KEY(owner, record)) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS verdict_row ON verdict(row) WHERE row IS NOT NULL;
    CREATE INDEX IF NOT EXISTS verdict_block ON verdict(block) WHERE block IS NOT NULL;
    CREATE TABLE IF NOT EXISTS visibility (
        scope TEXT PRIMARY KEY, signature TEXT NOT NULL, seq INTEGER NOT NULL, problems TEXT NOT NULL);
"""
# Writes that never change a translation input; any action not listed here or in ROW_ACTIONS drops everything.
IGNORED = ("artifact.", "board.", "review.", "rules.", "work.", "mark.", "impact.", "guide.")
ROW_ACTIONS = ("knowledge.put", "knowledge.delete", "source.patch", "text.put", "translation.withdraw",
               "translation.submit", "decision.put")
EVERYTHING = object()  # a write that may change any row's inputs


def _connect(path):
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
        version = dict(conn.execute("SELECT key,value FROM meta")).get("format")
        if version != FORMAT:
            conn.executescript("DELETE FROM verdict; DELETE FROM meta;")
        return conn
    except BaseException:
        conn.close()  # an open handle would keep the file locked
        raise


def _open(store):
    """The index connection, or None when it cannot be written (verdicts are then computed directly). A
    corrupt index is deleted and created anew once; a busy or unwritable one is left alone."""
    conn = getattr(store, "_status", None)
    if conn is None:
        path = Path(store.path).with_suffix(".status.db")
        try:
            conn = _connect(path)
        except (sqlite3.OperationalError, OSError):
            conn = False
        except sqlite3.DatabaseError:
            conn = None
        if conn is None:  # corrupt
            try:
                for stale in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
                    stale.unlink(missing_ok=True)
                conn = _connect(path)
            except (sqlite3.Error, OSError):
                conn = False
        store._status = conn
    return conn or None


def release(store):
    conn = getattr(store, "_status", None)
    if conn:
        conn.close()
    store._status = None


def visibility_problems(store, editions, *, use_index=True):
    """The same visibility check for reading and translation. Key it by the structural inputs
    in play order, independently of text edits, verdicts and which snapshot a caller holds."""
    from emt.serialization import digest, dumps
    from emt.validation.source import story_visibility_problems

    def check():
        blocks = memo(store, "source_blocks", store.blocks)
        conn = _open(store) if use_index and not store.writing else None
        if conn is None:
            return story_visibility_problems(blocks, editions)
        scope = dumps(sorted(editions, key=dumps))
        # Keep entry flags even outside the scope: an edition can inherit its originals' entries.
        key = memo(store, "visibility_structure", lambda: digest("visibility-v1", dumps([
            (b["id"], b.get("edition"), b.get("kind"), b.get("route"), b.get("entry"),
             b.get("derived_from"), b.get("visible")) for b in blocks])))
        try:
            saved = conn.execute("SELECT problems FROM visibility WHERE scope=? AND signature=?", (scope, key)).fetchone()
            if saved:
                problems = json.loads(saved[0])
                if isinstance(problems, list) and all(isinstance(p, str) for p in problems):
                    return problems
        except (sqlite3.Error, ValueError):
            return story_visibility_problems(blocks, editions)
        problems = story_visibility_problems(blocks, editions)
        # The signature determines correctness. The event sequence only prevents an older
        # snapshot from evicting a newer cache entry while another command edits the source.
        try:
            conn.execute("INSERT INTO visibility VALUES (?,?,?,?) ON CONFLICT(scope) DO UPDATE SET "
                         "signature=excluded.signature, seq=excluded.seq, problems=excluded.problems "
                         "WHERE NOT ? OR visibility.seq <= excluded.seq",
                         (scope, key, store.latest_seq(), dumps(problems), store.snapshot))
        except sqlite3.Error:
            pass  # A busy or read-only index must not prevent checking the story.
        return problems
    return list(memo(store, ("story_visibility", frozenset(editions)), check))


# ---- what the selection settings select ----------------------------------------------

def _settings_files(store):
    """Content hashes of the files that select inputs; small files, so contents rather than timestamps."""
    from emt.documents.files import root as project_root
    from emt.documents.guides import manifest_bytes
    from emt.serialization import hasher
    root = project_root(store)
    found = {}
    for p in (root / "config" / "project.json", root / "config" / "loop" / "translate.json", root / "guides.yaml",
              *sorted((root / "config" / "rewrite").glob("*.json"))):
        try:
            contents = manifest_bytes(store) if p.name == "guides.yaml" else p.read_bytes()
            found[p.relative_to(root).as_posix()] = hasher(contents).hexdigest()
        except FileNotFoundError:
            pass
    return found


def _settings(store):
    """Hash of what selects database inputs: target language, tag definitions, translation channels and their
    tag permissions, rewrite routing."""
    from emt.consistency.hashes import signature
    from emt.database.translations import language_of
    from emt.documents import files as assets, guides
    plans = {p.stem: [{k: c[k] for k in ("id", "sources", "normalize", "rewrite", "assignments") if k in c}
                      for c in (assets.read_json(p, {}) or {}).get("channels", [])]
             for p in sorted((assets.root(store) / "config" / "rewrite").glob("*.json"))}
    loop = store.config_item("loop:translate")
    channels = (loop["data"].get("channels") or {}) if loop else {}
    # Registration decides whether a channel's inputs follow the loop's horizon; allowed tags limit that horizon.
    limits = {h: None if spec.get("allowed_tags") is None else sorted(spec["allowed_tags"]) for h, spec in channels.items()}
    return signature([language_of(store), guides.tagdefs(store), plans, limits])


# ---- rows a write can affect ------------------------------------------------------

class _Rows:
    """Rows and blocks of the current source, read when a pass first needs them."""
    def __init__(self, store):
        self.store = store

    @cached_property
    def rows(self):
        return {r["id"]: {"block": r["block"], "data": json.loads(r["data"])}
                for r in self.store.conn.execute("SELECT id,block,data FROM row WHERE active")}

    @cached_property
    def blocks(self):
        return {r["id"]: json.loads(r["data"]) for r in self.store.conn.execute("SELECT id,data FROM block WHERE active")}

    def block_of(self, row):
        found = self.store.conn.execute("SELECT block FROM row WHERE id=?", (row,)).fetchone()
        return found["block"] if found else None

    @cached_property
    def edition_rows(self):
        """{row: {block, data}} of the rows of adapted edition blocks."""
        return {r["id"]: {"block": r["block"], "data": json.loads(r["data"])} for r in self.store.conn.execute(
            "SELECT id,block,data FROM row WHERE active AND "
            f"block IN (SELECT id FROM block WHERE active AND NOT ({ORIGINAL_BLOCK}))")}

    @cached_property
    def editions(self):
        """{original block: edition blocks adapted from it}."""
        found = {}
        for bid, data in self.blocks.items():
            for origin in data.get("derived_from") or []:
                found.setdefault(origin, set()).add(bid)
        return found

    def adapted(self, blocks):
        """These blocks and the edition blocks adapted from them."""
        return set(blocks) | {e for b in blocks for e in self.editions.get(b, ())}

    def of_blocks(self, blocks):
        found = set()
        for block in set(blocks) - {None}:
            found.update(r["id"] for r in self.store.conn.execute("SELECT id FROM row WHERE block=? AND active", (block,)))
        return found

    def speaking(self, speaker):
        """Rows whose effective speaker, or a segment's, is ``speaker``."""
        from emt.consistency.inputs import effective_row, row_speakers
        return {rid for rid, r in self.rows.items() if speaker in row_speakers(effective_row(self.store, r["data"]))}

    def seeing(self, blocks):
        """Rows of these blocks and of every block whose packet shows them as context or synopsis."""
        blocks = set(blocks)
        return self.of_blocks(blocks | {b for b, data in self.blocks.items() if blocks & set(data.get("visible") or [])})

    def knowledge(self, key, data):
        """Rows whose inputs this revision of a knowledge entry could enter; EVERYTHING when unbounded."""
        from emt.consistency.inputs import knowledge_rows, matches, effective_row, row_tags
        if not isinstance(data, dict):
            return set()
        kind, _, name = key.partition(":")
        if kind == "world":
            return set()  # Only explicitly registered dependencies can be affected.
        if kind == "synopsis":
            return self.seeing([name])
        if kind == "blocktags":
            return self.seeing(self.adapted([name]))
        if kind == "speaker_override":
            row = self.rows.get(data.get("row_id"))
            return self.of_blocks([row["block"]]) if row else set()
        if kind == "term":
            word = data.get("source")
            return {r[0] for r in self.store.conn.execute(
                "SELECT id FROM row WHERE active AND instr(text, ?) > 0", (word,))} if word else set()
        scope = data.get("applies_to") or {}
        if scope.get("global") or data.get("scope") == "全作":
            return EVERYTHING
        from emt.consistency.inputs import block_data, origin_rows, origins
        found = set(knowledge_rows(data)) | set(scope.get("rows", []))
        if any(k in scope for k in ("blocks", "routes", "speakers", "tags", "match")):
            # Narrow candidate rows by block/route before scanning full row payloads.
            candidate_blocks = None
            if "blocks" in scope:
                candidate_blocks = self.adapted(scope["blocks"])
            if "routes" in scope:
                routes = set(scope["routes"])
                route_blocks = {b for b, bd in self.blocks.items() if bd.get("route") in routes}
                candidate_blocks = route_blocks if candidate_blocks is None else candidate_blocks & route_blocks
            if candidate_blocks is not None:
                candidates = [(r["id"], {"block": r["block"], "data": json.loads(r["data"])})
                              for chunk in _chunks(candidate_blocks)
                              for r in self.store.conn.execute(
                                  f"SELECT id,block,data FROM row WHERE active AND block IN ({','.join('?' * len(chunk))})", chunk)]
            else:
                candidates = self.rows.items()
            for rid, r in candidates:
                block = block_data(self.store, r["block"])
                if not block:
                    continue
                row = effective_row(self.store, r["data"])
                if matches(scope, row, block, row_tags(self.store, row, block) if "tags" in scope else [],
                           origins(self.store, row, block)):
                    found.add(rid)
        if not found:
            return found
        # Edition rows adapted from these rows read the same knowledge.
        for rid, r in self.edition_rows.items():
            if rid not in found:
                block = block_data(self.store, r["block"])
                if block and origin_rows(self.store, r["data"], block) & found:
                    found.add(rid)
        return found


_EVENT = "SELECT at||char(31)||actor||char(31)||action||char(31)||subject||char(31)||data FROM event WHERE seq={}"


def _fingerprint(text):
    from emt.serialization import hasher
    return hasher((text or "").encode("utf-8")).hexdigest()


def _marks(store):
    """The latest event sequence, its fingerprint and the tables' high-water marks, read in one
    statement: one snapshot. The fingerprint identifies a restored database that reached the same sequence again."""
    found = store.conn.execute(
        "SELECT (SELECT COALESCE(MAX(seq),0) FROM event), (SELECT COALESCE(MAX(id),0) FROM source_patch), "
        "(SELECT COALESCE(MAX(rowid),0) FROM knowledge_item), (SELECT COALESCE(MAX(id),0) FROM text), "
        f"(SELECT COALESCE(MAX(id),0) FROM stage_record), ({_EVENT.format('(SELECT MAX(seq) FROM event)')})").fetchone()
    return {**dict(zip(("seq", "patch", "knowledge", "text", "stage"), (str(v) for v in found[:5]))),
            "event": _fingerprint(found[5])}


def handoff_token(store):
    """Version the handoff result by project writes and the contents of its routing and input settings."""
    from emt.consistency.hashes import signature
    return signature([_marks(store), _settings_files(store)])


def _same_history(store, meta):
    """Whether the database still holds the event the index last processed (not a restored, rewritten one)."""
    found = store.conn.execute(_EVENT.format("?"), (int(meta["seq"]),)).fetchone()
    return int(meta["seq"]) == 0 or (found is not None and _fingerprint(found[0]) == meta.get("event"))


def affected(store, since, upto):
    """(rows, blocks, knowledge) whose records the writes between the marks ``since`` and ``upto`` may affect,
    EVERYTHING, or None when no write can change a translation input. ``knowledge`` tells whether source or
    knowledge changed, the only inputs of knowledge verdicts. Both bounds come from one snapshot, so a write
    committed meanwhile belongs to the next pass."""
    bounds = (int(since["seq"]), int(upto["seq"]))
    actions = {r[0] for r in store.conn.execute("SELECT action FROM event WHERE seq>? AND seq<=?", bounds)}
    if any(a not in ROW_ACTIONS and not a.startswith(IGNORED) for a in actions):
        return EVERYTHING
    touched = set()
    if actions.intersection(("board.edit", "board.persist")):
        for event, in store.conn.execute("SELECT data FROM event WHERE seq>? AND seq<=? "
                                         "AND action IN ('board.edit','board.persist')", bounds):
            touched.update(a[6:] for a in json.loads(event).get("anchors", []) if a.startswith("block:"))
    if not touched and not any(a in ROW_ACTIONS for a in actions):
        return None
    c = store.conn
    index = _Rows(store)
    rows, keys = index.of_blocks(touched), set()
    window = lambda name: (int(since[name]), int(upto[name]))

    def add(found):
        nonlocal rows
        if found is EVERYTHING:
            raise _Everything
        rows |= found

    try:
        for p in c.execute("SELECT kind,key,before,data FROM source_patch WHERE id>? AND id<=?", window("patch")):
            if p["kind"] == "row":
                # Edition rows without a row mapping stand for every row of their originals.
                blocks = index.adapted({json.loads(v)["block"] for v in (p["before"], p["data"]) if v})
                touched |= blocks
                add({p["key"]} | index.seeing(blocks))
            elif p["kind"] == "block":
                # Its rows read its data and horizon; the blocks that see it read it as context.
                blocks = index.adapted({p["key"]})
                touched |= blocks
                add(index.seeing(blocks))
            elif p["kind"] == "speaker":
                add(index.speaking(p["key"]))
            # Chapters and attached files enter no translation input.
        first_rev = {}
        for k in c.execute("SELECT rowid,key,rev,data FROM knowledge_item WHERE rowid>? AND rowid<=?", window("knowledge")):
            keys.add(k["key"])
            first_rev.setdefault(k["key"], k["rev"])
            add(index.knowledge(k["key"], json.loads(k["data"])))
        for key, rev in first_rev.items():
            previous = c.execute("SELECT data FROM knowledge_item WHERE key=? AND rev<? ORDER BY rev DESC LIMIT 1",
                                 (key, rev)).fetchone()
            if previous:
                add(index.knowledge(key, json.loads(previous["data"])))
        text_blocks, text_rows = set(), set()
        for t in c.execute("SELECT row,block FROM text WHERE id>? AND id<=?", window("text")):
            if t["block"]:
                text_blocks.add(t["block"])
            elif t["row"]:
                text_rows.add(t["row"])
        if text_rows:
            for chunk in _chunks(text_rows):
                text_blocks.update(r[0] for r in c.execute(
                    f"SELECT DISTINCT block FROM row WHERE id IN ({','.join('?' * len(chunk))})", chunk))
        if text_blocks:
            touched |= text_blocks
            add(index.of_blocks(text_blocks) | text_rows)
        elif text_rows:
            add(text_rows)
        for s in c.execute("SELECT row FROM stage_record WHERE id>? AND id<=?", window("stage")):
            add({s["row"]})
        # Records that declared these inputs, and knowledge whose validity rests on them, repeatedly. A
        # selection is registered only by its own row's records and a compose input only by its block's
        # texts, so both are covered by the rows and block texts already dropped.
        bindings_by_row, bindings_by_rule, bindings_loaded = {}, {}, False
        def ensure_bindings():
            nonlocal bindings_loaded
            if bindings_loaded:
                return
            bindings_loaded = True
            for d in c.execute("SELECT owner,key FROM dependency WHERE kind='binding'"):
                rule, row, _ = json.loads(d["key"])
                bindings_by_row.setdefault(row, []).append(d["owner"])
                bindings_by_rule.setdefault(rule, []).append(d["owner"])

        seen_rows, seen_keys, seen_blocks, seen_owners = set(), set(), set(), set()
        all_blocks = set(touched)
        while True:
            new_rows = rows - seen_rows
            new_keys = keys - seen_keys
            if new_rows:
                for chunk in _chunks(new_rows):
                    all_blocks.update(r[0] for r in c.execute(
                        f"SELECT DISTINCT block FROM row WHERE id IN ({','.join('?' * len(chunk))})", chunk))
            new_blocks = all_blocks - seen_blocks
            if not new_rows and not new_keys and not new_blocks:
                return rows, all_blocks - {None}, bool(keys) or upto["patch"] != since["patch"]
            seen_rows |= new_rows
            seen_keys |= new_keys
            seen_blocks |= new_blocks
            owners = set()
            if new_rows or new_keys:
                ensure_bindings()
                for r in new_rows:
                    owners.update(bindings_by_row.get(r, ()))
                for k in new_keys:
                    owners.update(bindings_by_rule.get(k, ()))
            for kind, values in (("source", new_rows), ("knowledge", new_keys), ("block", new_blocks)):
                for chunk in _chunks(values):
                    owners.update(r[0] for r in c.execute(
                        f"SELECT owner FROM dependency WHERE kind=? AND key IN ({','.join('?' * len(chunk))})", (kind, *chunk)))
            owners -= seen_owners
            seen_owners |= owners
            stage_ids, text_ids = [], []
            for owner in owners:
                kind, _, name = owner.partition(":")
                if kind == "knowledge":
                    if name not in keys:
                        keys.add(name)
                        item = store.knowledge_item(name, include_deleted=True)
                        add(index.knowledge(name, item["data"] if item else None))
                elif kind == "stage":
                    stage_ids.append(name)
                elif kind == "text":
                    text_ids.append(name)
            for chunk in _chunks(stage_ids):
                add({r[0] for r in c.execute(
                    f"SELECT row FROM stage_record WHERE id IN ({','.join('?' * len(chunk))})", chunk)})
            owner_blocks = set()
            for chunk in _chunks(text_ids):
                for r in c.execute(f"SELECT row,block FROM text WHERE id IN ({','.join('?' * len(chunk))})", chunk):
                    if r["row"]:
                        add({r["row"]})
                    elif r["block"]:
                        owner_blocks.add(r["block"])
            if owner_blocks:
                add(index.of_blocks(owner_blocks))
    except _Everything:
        return EVERYTHING


class _Everything(Exception):
    pass


# ---- passes and verdicts ------------------------------------------------------------

def _meta(conn):
    meta = dict(conn.execute("SELECT key,value FROM meta"))
    return meta if meta.get("format") == FORMAT else {}


def sync(store):
    """Bring the index up to the latest event and the settings files; returns the verdict generation (None when
    there is no index)."""
    def run():
        conn = _open(store)
        if conn is None:
            return None
        upto, files = _marks(store), json.dumps(_settings_files(store), sort_keys=True)
        meta = _meta(conn)
        same_files = meta.get("files") == files
        # Reads cached before this snapshot may predate a commit or a settings edit: the verdicts computed
        # from now on are kept under this pass's generation, so they must read at least this snapshot.
        refresh(store, int(upto["seq"]), force=not same_files)
        if same_files and meta["seq"] == upto["seq"] and meta.get("event") == upto["event"]:
            return meta["generation"]
        if _behind(store, meta, upto):
            return None
        conn.execute("BEGIN IMMEDIATE")
        try:
            meta = _meta(conn)  # another process may have passed meanwhile
            if not store.snapshot:
                upto, files = _marks(store), json.dumps(_settings_files(store), sort_keys=True)
                same_files = meta.get("files") == files
                refresh(store, int(upto["seq"]), force=not same_files)
                if same_files and meta["seq"] == upto["seq"] and meta.get("event") == upto["event"]:
                    conn.execute("ROLLBACK")
                    return meta["generation"]
            if _behind(store, meta, upto):
                conn.execute("ROLLBACK")
                return None
            settings = meta["settings"] if meta.get("files") == files else _settings(store)
            everything = (not meta or int(meta["seq"]) > int(upto["seq"]) or not _same_history(store, meta)
                          or settings != meta.get("settings"))
            found = None
            if not everything and int(meta["seq"]) < int(upto["seq"]):
                found = affected(store, meta, upto)
                everything = found is EVERYTHING
            if everything:
                conn.execute("DELETE FROM verdict")
            elif found:
                rows, blocks, knowledge = found
                conn.executemany("DELETE FROM verdict WHERE row=?", [(r,) for r in rows])
                conn.executemany("DELETE FROM verdict WHERE row IS NULL AND block=?", [(b,) for b in blocks])
                if knowledge:
                    # Knowledge verdicts rest on each other and on source rows: drop them all on such writes.
                    conn.execute("DELETE FROM verdict WHERE owner >= 'knowledge:' AND owner < 'knowledge;'")
            new = {"format": FORMAT, **upto, "files": files, "settings": settings,
                   "generation": str(int(meta.get("generation", "0")) + (1 if everything or found else 0))}
            conn.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", new.items())
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        return new["generation"]
    return memo(store, "status_generation", run)


def _behind(store, meta, upto):
    """A snapshot reader older than the index: its verdicts would describe a past state, so it reads without
    the index. (A live connection behind the index means a restored database, handled as a full drop.)"""
    return store.snapshot and bool(meta) and int(meta["seq"]) > int(upto["seq"])


def _chunks(values, size=500):
    values = list(values)
    return [values[i:i + size] for i in range(0, len(values), size)]


def _locate(store, owner):
    """(row, block) a record belongs to, so passes can drop its verdict."""
    kind, _, name = owner.partition(":")
    if kind == "stage":
        found = store.conn.execute("SELECT s.row,r.block FROM stage_record s JOIN row r ON r.id=s.row WHERE s.id=?", (name,)).fetchone()
        return (found["row"], found["block"]) if found else (None, None)
    if kind == "text":
        found = store.conn.execute("SELECT t.row,COALESCE(t.block,r.block) AS block FROM text t LEFT JOIN row r ON r.id=t.row "
                                   "WHERE t.id=?", (name,)).fetchone()
        return (found["row"], found["block"]) if found else (None, None)
    return None, None


def _verdicts(store, conn, keys, generation):
    """{(owner, record): saved verdict or None} for ``keys``, read by primary key and kept for the operation.
    Only verdicts of this operation's generation are read: another process may have passed newer writes since."""
    known = memo(store, "verdicts", dict)
    wanted = list(dict.fromkeys(k for k in keys if k not in known))
    for chunk in _chunks(wanted):
        known.update(dict.fromkeys(chunk))
        found = conn.execute(f"SELECT owner,record,bad FROM verdict WHERE owner IN ({','.join('?' * len(chunk))}) "
                             "AND (SELECT value FROM meta WHERE key='generation')=?", [*(owner for owner, _ in chunk), generation])
        known.update({(owner, record): saved for owner, record, saved in found if (owner, record) in known})
    return known


def prefetch(store, owners):
    """Read the saved verdicts of many records (``owners``: [(owner, record)]) in bulk."""
    generation = None if store.writing else sync(store)
    if generation is not None:
        _verdicts(store, _open(store), [(owner, str(record)) for owner, record in owners], generation)


_SAVE_VERDICT = ("INSERT OR REPLACE INTO verdict(owner,record,row,block,bad) SELECT ?,?,?,?,? "
                 "WHERE (SELECT value FROM meta WHERE key='generation')=?")


def stale_text_rows(store, block, heads):
    """Use the synchronized verdict index directly for a block. Only cache misses need dependency checks."""
    from emt.consistency.inputs import prefetch_sources
    from emt.database.dependencies import stale, _changed
    if not heads:
        return []
    generation = None if store.writing else sync(store)
    if generation is None:
        return [rid for rid, tid in heads.items() if stale(store, f"text:{tid}", 1)]
    conn = _open(store)
    known = _verdicts(store, conn, [(f"text:{tid}", "1") for tid in heads.values()], generation)
    misses = [(rid, f"text:{tid}") for rid, tid in heads.items() if known[f"text:{tid}", "1"] is None]
    if misses:
        prefetch_sources(store, [rid for rid, _ in misses])
        writes = []
        for rid, owner in misses:
            changes = _changed(store, owner, "1", None)
            known[owner, "1"] = changes
            writes.append((owner, "1", rid, block, json.dumps(changes, ensure_ascii=False), generation))
        # Publish only after evaluation: don't hold the index write lock while resolving inputs.
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany(_SAVE_VERDICT, writes)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return [rid for rid, tid in heads.items() if known[f"text:{tid}", "1"] not in ([], "[]")]


def _locate_many(store, owners):
    """{owner: (row, block)} for many owners in batched queries."""
    located = {}
    stage_ids, text_ids = [], []
    for owner in set(owners):
        kind, _, name = owner.partition(":")
        if kind == "stage":
            stage_ids.append(name)
        elif kind == "text":
            text_ids.append(name)
    for chunk in _chunks(stage_ids):
        for r in store.conn.execute(
                f"SELECT s.id,s.row,r.block FROM stage_record s JOIN row r ON r.id=s.row WHERE s.id IN ({','.join('?' * len(chunk))})",
                chunk):
            located[f"stage:{r['id']}"] = (r["row"], r["block"])
    for chunk in _chunks(text_ids):
        for r in store.conn.execute(
                f"SELECT t.id,t.row,COALESCE(t.block,r.block) AS block FROM text t LEFT JOIN row r ON r.id=t.row "
                f"WHERE t.id IN ({','.join('?' * len(chunk))})", chunk):
            located[f"text:{r['id']}"] = (r["row"], r["block"])
    return located


def flush(store):
    """Write verdicts buffered during an operation in one transaction."""
    cache = getattr(store, "_input_cache", None)
    if cache is None or not cache.pending_verdicts or store.writing:
        return
    pending = list(cache.pending_verdicts)
    cache.pending_verdicts.clear()
    conn = _open(store)
    if conn is None:
        return
    located = _locate_many(store, [owner for owner, _, _, _ in pending])
    writes = [(owner, record, *located.get(owner, (None, None)), payload, generation)
              for owner, record, payload, generation in pending]
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany(_SAVE_VERDICT, writes)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def bad(store, owner, record, compute):
    """The inputs of ``owner``/``record`` that changed, from the index or ``compute()``."""
    record = str(record)
    if store.writing:
        return compute()
    generation = sync(store)
    if generation is None:
        return memo(store, ("verdict", owner, record), compute)
    conn = _open(store)
    known = _verdicts(store, conn, [(owner, record)], generation)
    found = known[owner, record]
    if found is not None:
        return json.loads(found) if isinstance(found, str) else found
    result = compute()
    payload = json.dumps(result, ensure_ascii=False)
    cache = getattr(store, "_input_cache", None)
    if cache is not None:
        cache.pending_verdicts.append((owner, record, payload, generation))
    else:
        row, block = _locate(store, owner)
        conn.execute(_SAVE_VERDICT, (owner, record, row, block, payload, generation))
    known[(owner, record)] = result
    return result
