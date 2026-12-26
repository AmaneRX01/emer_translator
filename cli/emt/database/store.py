"""Project reads and writes in a single SQLite database.

Every write runs in one IMMEDIATE transaction and appends an ``event`` row, so
``latest_seq()`` changes exactly when the visible project state does.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import json
import re
import sqlite3
from pathlib import Path

from emt.serialization import now, dumps

from emt.errors import Conflict, ToolError
from emt.database.project_lock import locked
from emt.database.schema import migrate

ALL = object()  # Store.blocks: every edition, original work included
# A block of the original work; adapted edition blocks (stage 8) carry ``edition`` (and ``derived_from``).
ORIGINAL_BLOCK = "json_extract(data, '$.edition') IS NULL"


def edition_clause(edition, alias=""):
    """(SQL condition on a ``block`` row, parameters) selecting ``edition``: ALL, None (the original work)
    or an adapted edition's id."""
    col = f"{alias}.data" if alias else "data"
    if edition is ALL:
        return "1", ()
    if edition is None:
        return f"json_extract({col}, '$.edition') IS NULL", ()
    return f"json_extract({col}, '$.edition') = ?", (edition,)


class Store:
    def __init__(self, path, readonly=False, create=False, *, read_snapshot=False):
        # The project can be a junction into another installation. Shared files belong to the opening workspace.
        self.project_dir = Path(path).absolute().parent.parent
        self.path = Path(path).resolve()
        self.readonly = readonly or read_snapshot
        # A snapshot reader holds one read transaction for its whole operation; ``writing`` marks only ``tx``.
        self.snapshot = read_snapshot
        self.writing = False
        if not self.path.is_file() and not create:
            raise ToolError(f"项目数据库不存在: {self.path}")
        mode = "ro" if self.readonly else "rwc" if create else "rw"
        with nullcontext() if read_snapshot else locked(self.path):
            conn = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True,
                                   isolation_level=None, check_same_thread=False, timeout=30)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                if read_snapshot:
                    conn.execute("BEGIN")
                migrate(conn, create=create and not self.readonly)
                if not self.readonly:
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=FULL")
            except sqlite3.Error as exc:
                conn.close()
                raise ToolError(f"无法打开项目数据库：{exc}") from exc
            except BaseException:
                conn.close()
                raise
            self.conn = conn

    def close(self):
        from emt.consistency.status import release
        release(self)
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---- writing ---------------------------------------------------------

    @contextmanager
    def tx(self, actor, action, subject, data=None):
        if self.readonly:
            raise ToolError("只读连接不能写入")
        from emt.consistency.inputs import forget, refresh
        with locked(self.path):
            nested = self.conn.in_transaction
            self.conn.execute("SAVEPOINT nested_write" if nested else "BEGIN IMMEDIATE")
            writing, self.writing = self.writing, True
            try:
                # Validate against this transaction's snapshot, including any other session's last commit.
                refresh(self, self.latest_seq())
                before = self.conn.total_changes
                yield self.conn
                if self.conn.total_changes != before:
                    self.conn.execute("INSERT INTO event(at, actor, action, subject, data) VALUES (?,?,?,?,?)",
                                      (now(), actor, action, subject, dumps(data or {})))
                self.conn.execute("RELEASE nested_write" if nested else "COMMIT")
            except BaseException:
                if self.conn.in_transaction:
                    if nested:
                        self.conn.execute("ROLLBACK TO nested_write")
                        self.conn.execute("RELEASE nested_write")
                    else:
                        self.conn.execute("ROLLBACK")
                raise
            finally:
                self.writing = writing
                forget(self)

    def init_meta(self, values):
        from emt.documents import files as assets
        assets.put_project(self, values)

    def replace_source(self, source, actor="admin"):
        """Initial admission, then incremental adaptation of a validated full input."""
        from emt.database.source_delta import import_source, token
        if self.source_imported():
            return import_source(self, source, actor)
        with self.tx(actor, "source.import", "source", {"blocks": len(source.blocks), "rows": source.row_count}) as c:
            if self.source_imported():
                raise Conflict("另一个会话已导入原文，请重试以生成增量")
            # Texts, marks and decisions point at rows: check them at commit, once the rows are back.
            c.execute("PRAGMA defer_foreign_keys = ON")
            for table in ("row", "block", "chapter", "speaker", "source_extra"):
                c.execute(f"DELETE FROM {table}")
            c.executemany("INSERT INTO chapter(id,ord,title,first_block,data) VALUES (?,?,?,?,?)",
                          [(ch["id"], i, ch.get("title"), ch.get("first_block"), dumps(ch))
                           for i, ch in enumerate(source.chapters)])
            c.executemany("INSERT INTO block(id,ord,chapter,title,row_count,data) VALUES (?,?,?,?,?,?)",
                          [(b["id"], b.get("order", i), b.get("chapter"), b.get("title"), len(source.rows[b["id"]]), dumps(b))
                           for i, b in enumerate(source.blocks)])
            c.executemany("INSERT INTO row(id,block,ord,type,speaker_id,text,translatable,data) VALUES (?,?,?,?,?,?,?,?)",
                          [(r["id"], bid, i, r["type"], r.get("speaker_id"), r["text"],
                            int(bool(r.get("translatable", True))), dumps(r))
                           for bid, rows in source.rows.items() for i, r in enumerate(rows)])
            c.executemany("INSERT INTO speaker(id,name,data) VALUES (?,?,?)",
                          [(s["id"], s.get("name"), dumps(s)) for s in source.speakers])
            c.executemany("INSERT INTO source_extra(name,content) VALUES (?,?)", sorted(source.extras.items()))
            c.execute("INSERT INTO meta(key, value) VALUES ('source_imported', ?)", (dumps(now()),))
        return token(self)

    def register_harness(self, hid, stage, path, runners, data=None, actor="admin"):
        data = dict(data or {})
        with self.tx(actor, "harness.register", hid, {"stage": stage, "path": str(path)}) as c:
            if c.execute("SELECT 1 FROM harness WHERE id = ?", (hid,)).fetchone():
                raise ToolError(f"harness {hid} 已存在")
            c.execute("INSERT INTO harness VALUES (?,?,?,?,?,?,?)",
                      (hid, stage, str(Path(path).resolve()), "active", dumps(sorted(runners)), now(), dumps(data)))

    def update_harness(self, hid, status=None, data=None, actor="admin"):
        with self.tx(actor, "harness.update", hid, {"status": status}) as c:
            current = self._harness(c, hid)
            c.execute("UPDATE harness SET status = ?, data = ? WHERE id = ?",
                      (status or current["status"], dumps(data if data is not None else current["data"]), hid))

    def remove_harness(self, hid, actor="admin"):
        with self.tx(actor, "harness.remove", hid) as c:
            self._harness(c, hid)
            uses = self.harness_uses(hid)
            if uses:
                raise ToolError(f"harness {hid} 已有记录或被引用（{'、'.join(uses)}），只能停用（disable），不能删除登记")
            c.execute("DELETE FROM work_item WHERE owner=?", (hid,))
            c.execute("DELETE FROM harness WHERE id = ?", (hid,))

    # Columns that record a harness id: its submissions, reviews, texts, marks and board posts.
    HARNESS_COLUMNS = (("artifact", "harness", "提交"), ("review", "harness", "审阅"), ("text", "harness", "译文"),
                       ("mark", "harness", "标记"), ("board_item", "author", "讨论"), ("board_message", "author", "讨论回复"))

    def harness_uses(self, hid):
        """What records or references harness ``hid``: rows that name it, harnesses continuing from it, and
        management plans (``config/``) that name it or its ``channel:<hid>`` track."""
        from emt.documents.files import CONFIG_KINDS, read_json, root
        uses = [label for table, column, label in self.HARNESS_COLUMNS
                if self.conn.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (hid,)).fetchone()]
        uses += [f"harness {h['id']} 的 --from" for h in self.harnesses() if h["data"].get("from") == hid]
        for kind in CONFIG_KINDS:
            for path in sorted((root(self) / "config" / kind).glob("*.json")):
                if {hid, f"channel:{hid}"} & plan_harnesses(kind, read_json(path)):
                    uses.append(f"计划 config/{kind}/{path.name}")
        return uses

    def submit(self, hid, stage, kind, key, content, problems=(), actor=None):
        """Record one validated submission as the next version; returns the version number."""
        with self.tx(actor or f"harness:{hid}", "artifact.submit", f"{hid}/{kind}/{key}",
                     {"problems": len(problems)}) as c:
            version = c.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM artifact WHERE harness=? AND kind=? AND key=?",
                                (hid, kind, key)).fetchone()[0]
            c.execute("INSERT INTO artifact(harness, stage, kind, key, version, content, problems, created_at)"
                      " VALUES (?,?,?,?,?,?,?,?)",
                      (hid, stage, kind, key, version, dumps(content), dumps(list(problems)), now()))
            if not problems and stage in ("reading", "rules"):
                from emt.database.worklist import finish
                finish(self, hid, kind, key)
        return version

    def save_review(self, hid, kind, key, status, note, expected_rev, actor="user"):
        """Write a review; ``expected_rev`` must equal the stored rev (0 for a new review)."""
        with self.tx(actor, "review.save", f"{hid}/{kind}/{key}", {"status": status}) as c:
            artifact = self.artifact(hid, kind, key)
            if artifact is None:
                raise ToolError("产物不存在")
            row = c.execute("SELECT rev FROM review WHERE harness=? AND kind=? AND key=?", (hid, kind, key)).fetchone()
            current = row["rev"] if row else 0
            if expected_rev != current:
                raise Conflict("此条审阅已在其他页面更新，请刷新后核对")
            from emt.consistency.inputs import value_signature
            c.execute("INSERT OR REPLACE INTO review(harness,kind,key,status,note,rev,at,artifact_signature) VALUES (?,?,?,?,?,?,?,?)",
                      (hid, kind, key, status, note, current + 1, now(), value_signature([artifact["content"], artifact["problems"]])))
        return self.review(hid, kind, key)

    def put_knowledge(self, key, body, data=None, deleted=False, actor="admin", expected_rev=None, dependencies=None, expected_value=None, rework_reason=None):
        """Add a revision of one knowledge entry when it changed; returns the current rev."""
        data = data or {}
        from emt.documents.files import CONFIG_KINDS
        if key.split(":", 1)[0] in (*CONFIG_KINDS, "meta", "guide", "tagdef"):
            raise ToolError("此对象由外部文件独立维护，不能写入知识数据库")
        with self.tx(actor, "knowledge.delete" if deleted else "knowledge.put", key,
                     {"reason": rework_reason} if rework_reason else None) as c:
            current = self.knowledge_item(key, include_deleted=True)
            if expected_value is not None:
                from emt.consistency.inputs import value_signature, knowledge_value
                actual = value_signature(knowledge_value(current)) if current and not current["deleted"] else "missing"
                if expected_value != actual:
                    raise Conflict("知识内容已变化，请重新读取")
            current_rev = current["rev"] if current else 0
            if expected_rev is not None and expected_rev != current_rev:
                raise Conflict(f"知识 {key} 已更新（当前 rev {current_rev}）")
            from emt.database import worklist
            kind, _, name = key.partition(":")
            if rework_reason and deleted:
                worklist.queue(self, "", kind, name, rework_reason)
            elif not deleted:
                worklist.finish(self, "", kind, name)
            if current and current["body"] == body and current["data"] == data and current["deleted"] == deleted and dependencies is None:
                return current_rev
            if current is None and deleted:
                raise ToolError(f"没有知识条目 {key}")
            rev = current_rev + 1
            c.execute("INSERT INTO knowledge_item VALUES (?,?,?,?,?,?,?)",
                      (key, rev, body, dumps(data), int(deleted), actor, now()))
            from emt.database import dependencies as deps
            deps.register(self, f"knowledge:{key}", rev, self._evidence(data, dependencies))
            if dependencies is None and not deleted:
                self._keep_evidence(c, key, current, data, rev)
            c.execute("DELETE FROM dependency WHERE owner=? AND revision!=?", (f"knowledge:{key}", str(rev)))
            deps.knowledge_impacts(self, key, rev)
        return rev

    def _evidence(self, data, stated):
        """What a revision rests on: the ``stated`` dependencies and the rows it cites (refs, members) at
        their current content."""
        from emt.consistency.inputs import knowledge_rows, source_value
        stated = [] if stated is None else stated
        if not isinstance(stated, list):
            return stated  # rejected by ``register``
        named = {(d.get("kind"), d.get("key"), d.get("path", "")) for d in stated if isinstance(d, dict)}
        return stated + [{"kind": "source", "key": r} for r in sorted(knowledge_rows(data))
                         if ("source", r, "") not in named and source_value(self, r) is not None]

    def _keep_evidence(self, c, key, current, data, rev):
        """A revision written without stated dependencies also keeps whatever else the previous revision
        declared, at the content recorded then."""
        from emt.consistency.inputs import knowledge_rows
        if current and not current["deleted"]:
            # Rows the previous revision cited were its derived evidence; drop those no longer cited.
            dropped = knowledge_rows(current["data"]) | knowledge_rows(data)
            kept = [(f"knowledge:{key}", str(rev), r["kind"], r["key"], r["path"], r["ref"]) for r in c.execute(
                "SELECT kind,key,path,ref FROM dependency WHERE owner=? AND revision=?",
                (f"knowledge:{key}", str(current["rev"]))).fetchall()
                    if not (r["kind"] == "source" and not r["path"] and r["key"] in dropped)]
            if kept:
                c.executemany("INSERT INTO dependency(owner,revision,kind,key,path,ref) VALUES (?,?,?,?,?,?)", kept)

    # ---- reading ---------------------------------------------------------

    def knowledge_item(self, key, include_deleted=False):
        """Working (latest) revision of one entry."""
        row = self.conn.execute("SELECT * FROM knowledge_item WHERE key = ? ORDER BY rev DESC LIMIT 1", (key,)).fetchone()
        item = _knowledge_dict(row) if row else None
        return item if item and (include_deleted or not item["deleted"]) else None

    def knowledge_items(self, prefix=""):
        """Working revision of every live entry whose key starts with ``prefix``, by key."""
        rows = self.conn.execute(
            "SELECT k.* FROM knowledge_item k WHERE k.key >= ? AND k.key < ? AND k.rev = "
            "(SELECT MAX(rev) FROM knowledge_item j WHERE j.key = k.key) AND NOT k.deleted ORDER BY k.key",
            (prefix, prefix + "\uffff"))
        return [_knowledge_dict(r) for r in rows]


    @staticmethod
    def _harness(c, hid):
        row = c.execute("SELECT * FROM harness WHERE id = ?", (hid,)).fetchone()
        if row is None:
            raise ToolError(f"没有登记 harness {hid}")
        return _harness_dict(row)

    def technical_meta(self):
        return {r["key"]: json.loads(r["value"]) for r in self.conn.execute("SELECT key, value FROM meta")}

    def source_imported(self):
        return self.conn.execute("SELECT 1 FROM meta WHERE key='source_imported'").fetchone() is not None

    def meta(self):
        from emt.documents import files as assets
        return {**self.technical_meta(), **assets.project(self)}

    def config_item(self, key):
        from emt.documents.files import config
        return config(self, key)

    def put_config(self, key, data, deleted=False):
        from emt.documents.files import put_config
        return put_config(self, key, data, deleted=deleted)

    def latest_seq(self):
        return self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM event").fetchone()[0]

    def chapters(self):
        return [json.loads(r["data"]) for r in self.conn.execute("SELECT data FROM chapter WHERE active ORDER BY ord")]

    def speakers(self):
        return {r["id"]: json.loads(r["data"]) for r in self.conn.execute("SELECT id, data FROM speaker WHERE active")}

    def blocks(self, edition=ALL):
        """Active blocks in play order: all of them, the original work (``edition=None``) or one adapted edition."""
        where, params = edition_clause(edition)
        return [{**json.loads(r["data"]), "row_count": r["row_count"]}
                for r in self.conn.execute(f"SELECT data, row_count FROM block WHERE active AND {where} ORDER BY ord", params)]

    def block(self, bid):
        row = self.conn.execute("SELECT data, row_count FROM block WHERE id = ? AND active", (bid,)).fetchone()
        return {**json.loads(row["data"]), "row_count": row["row_count"]} if row else None

    def rows(self, bid, offset=0, limit=-1):
        return [json.loads(r["data"]) for r in self.conn.execute(
            "SELECT data FROM row WHERE block = ? AND active ORDER BY ord LIMIT ? OFFSET ?", (bid, limit, offset))]

    def row_blocks(self, ids):
        """{row id: block id} for the given row ids that exist."""
        ids = list(ids)
        found = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            found.update((r["id"], r["block"]) for r in self.conn.execute(
                f"SELECT id, block FROM row WHERE active AND id IN ({','.join('?' * len(chunk))})", chunk))
        return found

    def search(self, text, blocks=None, limit=100, regex=False, type=None, speaker=None, originals=False, offset=0):
        """Rows in play order whose text contains ``text`` (or matches it as a regex), with ``block``;
        ``originals``: only in blocks of the original work.

        ``type`` / ``speaker`` also match a mixed message's segments (segments inherit the speaker).
        """
        sql, args = "SELECT r.data, r.block FROM row r JOIN block b ON b.id = r.block", []
        where = ["r.active", "b.active"]
        if originals:
            where.append("json_extract(b.data, '$.edition') IS NULL")
        if not regex:
            where.append("instr(r.text, ?) > 0")
            args.append(text)
        if blocks is not None:
            blocks = list(blocks)
            if not blocks:
                return []
            if len(blocks) <= 500:
                where.append(f"r.block IN ({','.join('?' * len(blocks))})")
                args += blocks
                block_filter = None
            else:
                block_filter = set(blocks)
        else:
            block_filter = None
        if where:
            sql += " WHERE " + " AND ".join(where)
        pattern = re.compile(text) if regex else None
        hits = []
        for r in self.conn.execute(sql + " ORDER BY b.ord, r.ord", args):
            if block_filter is not None and r["block"] not in block_filter:
                continue
            row = json.loads(r["data"])
            if pattern is not None and not pattern.search(row["text"]):
                continue
            segments = row.get("segments") or []
            if type and row["type"] != type and not any(s.get("type") == type for s in segments):
                continue
            if speaker and row.get("speaker_id") != speaker and not any(
                    s.get("speaker_id", row.get("speaker_id")) == speaker for s in segments):
                continue
            if offset:
                offset -= 1
                continue
            hits.append({**row, "block": r["block"]})
            if limit is not None and len(hits) >= limit:
                break
        return hits

    def source_extra(self, name):
        row = self.conn.execute("SELECT content FROM source_extra WHERE name = ? AND active", (name,)).fetchone()
        return row["content"] if row else None

    def current_block_texts(self, track, language, blocks):
        """{block: current block-anchored text record on ``track``} for the given blocks."""
        blocks = list(dict.fromkeys(blocks))
        if not blocks:
            return {}
        found = {}
        for start in range(0, len(blocks), 500):
            chunk = blocks[start:start + 500]
            found.update((r["block"], dict(r)) for r in self.conn.execute(
                f"SELECT * FROM text t WHERE track=? AND language=? AND block IN ({','.join('?' * len(chunk))}) "
                "AND NOT EXISTS(SELECT 1 FROM text n WHERE n.parent=t.id)", [track, language, *chunk]))
        return found

    def current_block_text(self, block, track, language):
        return self.current_block_texts(track, language, [block]).get(block)

    def harness(self, hid):
        row = self.conn.execute("SELECT * FROM harness WHERE id = ?", (hid,)).fetchone()
        return _harness_dict(row) if row else None

    def harness_at(self, path):
        row = self.conn.execute("SELECT * FROM harness WHERE path = ?", (str(Path(path).resolve()),)).fetchone()
        return _harness_dict(row) if row else None

    def harnesses(self):
        return [_harness_dict(r) for r in self.conn.execute("SELECT * FROM harness ORDER BY stage, id")]

    def artifact(self, hid, kind, key, version=None):
        table = "current_artifact" if version is None else "artifact"
        sql = f"SELECT * FROM {table} WHERE harness=? AND kind=? AND key=?"
        args = [hid, kind, key]
        if version is not None:
            sql, args = sql + " AND version=?", args + [version]
        row = self.conn.execute(sql + " ORDER BY version DESC LIMIT 1", args).fetchone()
        return _artifact_dict(row) if row else None

    def artifacts(self, hid=None, kind=None, content=True):
        """Latest version of each artifact, optionally filtered."""
        where, args = [], []
        for column, value in (("harness", hid), ("kind", kind)):
            if value is not None:
                where.append(f"a.{column} = ?")
                args.append(value)
        columns = "a.*" if content else "a.id, a.harness, a.stage, a.kind, a.key, a.version, a.problems, a.created_at"
        sql = f"SELECT {columns} FROM current_artifact a WHERE 1"
        if where:
            sql += " AND " + " AND ".join(where)
        return [_artifact_dict(r) for r in self.conn.execute(sql + " ORDER BY a.harness, a.kind, a.key", args)]

    def review(self, hid, kind, key):
        row = self.conn.execute("SELECT * FROM review WHERE harness=? AND kind=? AND key=?", (hid, kind, key)).fetchone()
        return dict(row) if row else None


def plan_harnesses(kind, plan):
    """The harness ids and ``channel:<harness>`` tracks a management plan ``config/<kind>/*.json`` names:
    translation loop channels; compose channels' sources, rewriter and normalizer, also per block; review
    tracks; adapted editions' rewriter and normalizer."""
    plan = plan if isinstance(plan, dict) else {}
    if kind == "loop":
        found = list(plan.get("channels") or {})
    elif kind == "rewrite":
        channels = [c for c in plan.get("channels") or [] if isinstance(c, dict)]
        channels += [a for c in channels for a in (c.get("assignments") or {}).values() if isinstance(a, dict)]
        found = [h for c in channels for h in (c.get("rewrite"), c.get("normalize"), *(c.get("sources") or []))]
    elif kind == "purify":
        found = [plan.get("core"), *(plan.get("alternatives") or []), *(plan.get("overrides") or {}).values(),
                 *(t for tracks in (plan.get("block_alternatives") or {}).values() for t in tracks)]
    elif kind == "adapt":
        found = [h for e in plan.get("editions") or [] if isinstance(e, dict) for h in (e.get("rewrite"), e.get("normalize"))]
    else:
        raise ValueError(f"unknown plan kind {kind}")
    return {h for h in found if isinstance(h, str)}


def _harness_dict(row):
    return {**dict(row), "runners": json.loads(row["runners"]), "data": json.loads(row["data"])}


def _artifact_dict(row):
    data = dict(row)
    if "content" in data:
        data["content"] = json.loads(data["content"])
    data["problems"] = json.loads(data["problems"])
    return data


def _knowledge_dict(row):
    return {**dict(row), "data": json.loads(row["data"]), "deleted": bool(row["deleted"])}


