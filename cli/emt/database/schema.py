"""SQLite schema. PRAGMA user_version records the schema a project was created with."""

import sqlite3

from emt.errors import ToolError

SCHEMA = """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

    CREATE TABLE chapter (
        id TEXT PRIMARY KEY, ord INTEGER NOT NULL, title TEXT, first_block TEXT, data TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE block (
        id TEXT PRIMARY KEY, ord INTEGER NOT NULL, chapter TEXT, title TEXT, row_count INTEGER NOT NULL,
        data TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE row (
        id TEXT PRIMARY KEY, block TEXT NOT NULL REFERENCES block(id), ord INTEGER NOT NULL,
        type TEXT NOT NULL, speaker_id TEXT, text TEXT NOT NULL, translatable INTEGER NOT NULL,
        data TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
    CREATE INDEX row_block ON row(block, ord);
    CREATE INDEX row_continuation ON row(json_extract(data,'$.continuation_of'));
    CREATE TABLE speaker (id TEXT PRIMARY KEY, name TEXT, data TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
    -- Other source files kept verbatim (choices, graph, images ...).
    CREATE TABLE source_extra (name TEXT PRIMARY KEY, content TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);

    -- Script changes after the first import: one batch per change, one patch per object.
    CREATE TABLE source_batch (id INTEGER PRIMARY KEY, actor TEXT NOT NULL, note TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE source_patch (
        id INTEGER PRIMARY KEY, batch INTEGER NOT NULL REFERENCES source_batch(id),
        kind TEXT NOT NULL, key TEXT NOT NULL, op TEXT NOT NULL, before TEXT, data TEXT NOT NULL,
        parent INTEGER REFERENCES source_patch(id), reverts INTEGER REFERENCES source_patch(id));
    CREATE INDEX source_patch_object ON source_patch(kind,key,id);

    CREATE TABLE harness (
        id TEXT PRIMARY KEY, stage TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
        runners TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL);

    -- Every submission is a new version; the latest one per (harness, kind, key) is current.
    CREATE TABLE artifact (
        id INTEGER PRIMARY KEY, harness TEXT NOT NULL REFERENCES harness(id), stage TEXT NOT NULL,
        kind TEXT NOT NULL, key TEXT NOT NULL, version INTEGER NOT NULL, content TEXT NOT NULL,
        problems TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (harness, kind, key, version));
    CREATE INDEX artifact_kind ON artifact(kind, key);

    -- Work a harness still owes: its submissions for (kind, key) are not current until resubmitted.
    CREATE TABLE work_item (
        owner TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, reason TEXT NOT NULL, ticket INTEGER NOT NULL,
        PRIMARY KEY(owner,kind,key));
    CREATE TABLE work_admission (harness TEXT PRIMARY KEY REFERENCES harness(id) ON DELETE CASCADE);
    CREATE VIEW current_artifact AS SELECT a.* FROM artifact a WHERE
        a.version=(SELECT MAX(b.version) FROM artifact b WHERE b.harness=a.harness AND b.kind=a.kind AND b.key=a.key)
        AND NOT EXISTS(SELECT 1 FROM work_item w WHERE w.owner=a.harness AND w.kind=a.kind AND w.key=a.key);

    -- Human review of one artifact (harness, kind, key); rev is the optimistic-concurrency counter.
    CREATE TABLE review (
        harness TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
        status TEXT NOT NULL, note TEXT NOT NULL,
        rev INTEGER NOT NULL, at TEXT NOT NULL, artifact_signature TEXT NOT NULL, PRIMARY KEY (harness, kind, key));

    -- Append-only change log; seq doubles as the change counter for UI revalidation.
    CREATE TABLE event (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, actor TEXT NOT NULL,
        action TEXT NOT NULL, subject TEXT NOT NULL, data TEXT NOT NULL);

    -- docs/data-model.md: source is the anchor; every text, mark and decision is stored once and referenced by id.
    CREATE TABLE text (
        id INTEGER PRIMARY KEY, row TEXT REFERENCES row(id), block TEXT REFERENCES block(id),
        track TEXT NOT NULL, body TEXT NOT NULL, parent INTEGER REFERENCES text(id),
        stage TEXT NOT NULL, harness TEXT, created_at TEXT NOT NULL, note TEXT,
        language TEXT NOT NULL, source_signature TEXT,
        CHECK ((row IS NULL) != (block IS NULL)));
    CREATE INDEX text_row ON text(row, track);
    CREATE INDEX text_block ON text(block, track);
    CREATE INDEX text_language ON text(row, language, track);
    CREATE INDEX text_track_lang ON text(track, language, row);
    CREATE UNIQUE INDEX text_successor ON text(parent) WHERE parent IS NOT NULL;
    -- Character spans of restored term substitutions in a channel text: [[start, end, marker], ...].
    CREATE TABLE term_positions (text_id INTEGER PRIMARY KEY REFERENCES text(id), spans TEXT NOT NULL);

    CREATE TABLE mark (
        id INTEGER PRIMARY KEY, anchor TEXT NOT NULL, class TEXT NOT NULL, level TEXT NOT NULL,
        reason TEXT NOT NULL, refs TEXT NOT NULL, stage TEXT NOT NULL, harness TEXT,
        superseded_by INTEGER REFERENCES mark(id), created_at TEXT NOT NULL);
    CREATE INDEX mark_anchor ON mark(anchor, class);

    CREATE TABLE decision (
        id INTEGER PRIMARY KEY, anchor TEXT NOT NULL, text INTEGER NOT NULL REFERENCES text(id),
        note TEXT NOT NULL, marks TEXT NOT NULL, stage TEXT NOT NULL, by TEXT NOT NULL,
        superseded_by INTEGER REFERENCES decision(id), at TEXT NOT NULL);
    CREATE INDEX decision_anchor ON decision(anchor);

    -- Sentence lifecycle: each phase of a row selects a text; records are never rewritten.
    CREATE TABLE stage_record (
        id INTEGER PRIMARY KEY, row TEXT NOT NULL REFERENCES row(id), language TEXT NOT NULL,
        phase TEXT NOT NULL, text INTEGER NOT NULL REFERENCES text(id),
        upstream_phase TEXT, upstream_signature TEXT, source_signature TEXT,
        actor TEXT NOT NULL, origin TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX stage_record_row ON stage_record(row,language,phase,id);

    -- One revision per change of a knowledge entry (term, rule, world, synopsis ...).
    CREATE TABLE knowledge_item (
        key TEXT NOT NULL, rev INTEGER NOT NULL, body TEXT, data TEXT NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0, by TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (key, rev));

    -- Input paths and content hashes an artifact, text or knowledge revision was produced from.
    CREATE TABLE dependency (
        owner TEXT NOT NULL, revision TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
        path TEXT NOT NULL DEFAULT '', ref TEXT, PRIMARY KEY(owner,revision,kind,key,path));
    CREATE INDEX dependency_input ON dependency(kind,key);
    CREATE TABLE impact (
        id INTEGER PRIMARY KEY, batch INTEGER REFERENCES source_batch(id), kind TEXT NOT NULL,
        key TEXT NOT NULL, reason TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL);
    CREATE TABLE impact_resolution (
        id INTEGER PRIMARY KEY, impact INTEGER NOT NULL REFERENCES impact(id),
        status TEXT NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
    CREATE INDEX impact_resolution_impact ON impact_resolution(impact, id);

    CREATE TABLE board_item (
        id INTEGER PRIMARY KEY, stage TEXT NOT NULL, anchor TEXT NOT NULL, kind TEXT NOT NULL,
        title TEXT NOT NULL, body TEXT NOT NULL, author TEXT NOT NULL, blocking INTEGER NOT NULL,
        status TEXT NOT NULL, resolution TEXT NOT NULL, rev INTEGER NOT NULL, data TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE board_message (
        id INTEGER PRIMARY KEY, item INTEGER NOT NULL REFERENCES board_item(id), author TEXT NOT NULL,
        kind TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL, item_signature TEXT NOT NULL);
"""
VERSION = 1


def migrate(conn, *, create):
    """Validate the storage format or create the schema in an empty database."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current == VERSION:
        return
    if not create or current != 0 or conn.execute("SELECT 1 FROM sqlite_master").fetchone():
        raise ToolError(f"数据库结构版本 {current} 与工具的 {VERSION} 不同")
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        # executescript would commit the surrounding transaction; run complete statements one by one.
        statement = ""
        for line in SCHEMA.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                conn.execute(statement)
                statement = ""
        conn.execute(f"PRAGMA user_version = {VERSION}")
        if own_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if own_transaction and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
