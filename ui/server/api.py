"""Review API over the project database (projects/<p>/data/project.db).

Reads use pooled read-only database connections; consistency verdicts come from the status index.
Every response carries the project's change counter (and a stamp of the user's files) as ETag, and
/changes long-polls that counter so the browser only refetches what changed.
"""
from __future__ import annotations

from concurrent.futures import Future
from contextlib import contextmanager
import json
import queue
import threading
import time

from emt.errors import Conflict, ToolError
from emt.paths import check_name
from emt.database import Store

POOL_SIZE = 4
RETRY_AFTER = 2.0  # seconds a failed pool open is reported to further requests before opening again
REVIEW_STATUSES = ("reviewed", "question", "unreviewed")


class RequestError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Pool:
    def __init__(self, path):
        self.path = path
        self.idle = queue.LifoQueue()
        self.view_lock = threading.Lock()
        self.pending_views = {}
        self.last_views = {}
        # Store initialization takes the project lock. Open readers before an
        # overview can hold that lock while it builds the consistency index.
        try:
            for _ in range(POOL_SIZE):
                self.idle.put(Store(path, readonly=True))
        except BaseException:
            while not self.idle.empty():
                self.idle.get_nowait().close()
            raise

    @contextmanager
    def connection(self):
        store = self.idle.get()
        try:
            yield store
        finally:
            self.idle.put(store)

    def read_view(self, name, version, reader, *args, version_of=None):
        # Navigation can abort fetches while their workers are still running.
        # Join identical in-flight reads before checking out a DB connection.
        key = (name, version)
        with self.view_lock:
            last = self.last_views.get(name)
            if last and last[0] == version:
                return last[1]
            pending = self.pending_views.get(key)
            owner = pending is None
            if owner:
                self.pending_views[key] = pending = Future()
        if not owner:
            return pending.result()
        try:
            from emt.consistency.inputs import operation
            with self.connection() as store:
                result = operation(store, reader, store, *args)
                if version_of and version_of(store) == version:
                    with self.view_lock:
                        self.last_views[name] = (version, result)
            pending.set_result(result)
            return result
        except BaseException as exc:
            pending.set_exception(exc)
            raise
        finally:
            with self.view_lock:
                del self.pending_views[key]


class Api:
    def __init__(self, layout):
        self.layout = layout
        self.pools = {}
        self.stamps = {}
        self.lock = threading.Lock()  # guards the dictionaries only; never held while waiting on a project
        self.write_locks = {}
        self.opening = {}  # project -> lock held while its reader pool opens
        self.failures = {}  # project -> (monotonic time, message) of the last failed open

    def write_lock(self, project):
        """Writes to one project are serialized; other projects are not held up."""
        with self.lock:
            return self.write_locks.setdefault(project, threading.Lock())

    def pool(self, project):
        """The project's reader pool, opened on first use. Opening takes the project's file lock (a CLI writer
        may hold it for a while), so it runs under a per-project lock: other projects are never held up, and
        requests arriving while an open just failed get the failure at once instead of queueing for their own
        full wait."""
        check_name(project, "项目名")
        with self.lock:
            pool = self.pools.get(project)
            if pool is not None:
                return pool
            opening = self.opening.setdefault(project, threading.Lock())
        with opening:
            with self.lock:
                pool = self.pools.get(project)
                failed = self.failures.get(project)
            if pool is not None:
                return pool
            if failed and time.monotonic() - failed[0] < RETRY_AFTER:
                raise RequestError(failed[1], 503)
            db = self.layout.db(project)
            if not db.is_file():
                raise RequestError("项目不存在", 404)
            try:
                pool = Pool(db)
            except ToolError as exc:
                with self.lock:
                    self.failures[project] = (time.monotonic(), str(exc))
                raise RequestError(str(exc), 503) from exc
            with self.lock:
                self.failures.pop(project, None)
                self.pools[project] = pool
            return pool

    @contextmanager
    def read(self, project):
        with self.pool(project).connection() as store:
            yield store

    def seq(self, project):
        with self.read(project) as store:
            return store.latest_seq()

    # ---- GET ---------------------------------------------------------------

    def projects(self):
        return {"projects": self.layout.project_names()}

    def blocks(self, store):
        done = {}
        for r in store.conn.execute("SELECT key, harness, kind FROM current_artifact"):
            done.setdefault(r["key"], []).append(f"{r['harness']}/{r['kind']}")
        return {"chapters": store.chapters(),
                "blocks": [{k: b.get(k) for k in ("id", "chapter", "title", "row_count", "edition")} | {"artifacts": done.get(b["id"], [])}
                           for b in store.blocks()]}

    def block(self, store, bid, offset=0, limit=200, *, translation_mode="full"):
        from emt.database import translations
        block = store.block(bid)
        if block is None:
            raise RequestError("没有该剧情块", 404)
        limit = max(1, min(limit, 1000))
        retranslation = {}
        if translation_mode == "submitted" and not offset:
            from emt.consistency.inputs import value_signature
            from emt.workflows.loop import Loop
            # Read the action tokens before the displayed candidates. If a worker submits mid-read,
            # the older token will fail the write check rather than withdraw the worker's new text.
            retranslation = {hid: value_signature(ids) for hid, ids in
                             Loop(store).retranslation_results(bid).items()}
        rows = store.rows(bid, offset, limit)
        if translation_mode == "submitted":
            candidates = translations.submitted_candidates(store, [r["id"] for r in rows if r.get("translatable", True)])
            rows = [{**r, "translation": {"candidates": candidates[r["id"]]} if r["id"] in candidates else None}
                    for r in rows]
        elif translation_mode != "0":
            rows = [{**r, "translation": translations.get(store, r["id"]) if r.get("translatable", True) else None}
                    for r in rows]
        if offset:
            # Later pages extend the first one, which carries the speakers and the block's artifacts.
            return {"block": block, "offset": offset, "limit": limit, "rows": rows}
        reviews = {(r["harness"], r["kind"]): r for r in store.conn.execute(
            "SELECT * FROM review WHERE key = ?", (bid,)).fetchall()}
        artifacts = []
        for a in store.conn.execute("SELECT * FROM current_artifact WHERE key=? ORDER BY harness,kind", (bid,)):
            content, problems = json.loads(a["content"]), json.loads(a["problems"])
            artifacts.append({"id": a["id"], "harness": a["harness"], "kind": a["kind"], "key": a["key"],
                              "content": content, "problems": problems, "created_at": a["created_at"],
                              "review": _review(reviews.get((a["harness"], a["kind"])), [content, problems])})
        result = {"block": block, "offset": offset, "limit": limit, "speakers": store.speakers(), "rows": rows,
                  "artifacts": artifacts}
        if translation_mode == "submitted":
            result["retranslation"] = retranslation
        return result

    def search(self, store, text, limit=100):
        if not text:
            raise RequestError("缺少查找文字")
        limit = max(1, min(limit, 500))
        hits = store.search(text, limit=limit)
        return {"query": text, "hits": hits, "truncated": len(hits) >= limit}

    def stamp(self, project):
        """The project's document-file stamp, rescanned at most once a second (without holding the global lock)."""
        now = time.monotonic()
        with self.lock:
            at, value = self.stamps.get(project, (0, None))
            if value is not None and now - at < 1:
                return value
        from emt.documents.catalog import stamp
        value = stamp(self.layout.project(project))
        with self.lock:
            self.stamps[project] = (time.monotonic(), value)
        return value

    def invalidate_stamp(self, project=None):
        with self.lock:
            if project is None:
                self.stamps.clear()
            else:
                self.stamps.pop(project, None)

    def changes(self, project, since, wait=25.0, files=None):
        """Return as soon as the change counter passes ``since`` (or after ``wait`` seconds)."""
        deadline = time.monotonic() + max(0.0, min(wait, 55.0))
        while True:
            seq = self.seq(project)
            current_files = self.stamp(project)
            if seq > since or (files is not None and files != current_files) or time.monotonic() >= deadline:
                return {"seq": seq, "files": current_files}
            time.sleep(0.5)

    # ---- POST ---------------------------------------------------------------

    def save_review(self, project, body):
        if not isinstance(body, dict):
            raise RequestError("请求必须是对象")
        harness, kind, key = (body.get(k) for k in ("harness", "kind", "key"))
        status, note, rev = body.get("status"), body.get("note", ""), body.get("rev", 0)
        if not all(isinstance(v, str) and v for v in (harness, kind, key)):
            raise RequestError("审阅目标无效")
        if kind == "reading":
            raise RequestError("逐块梗概仅供查看")
        if status not in REVIEW_STATUSES or not isinstance(note, str) or len(note) > 20000 or type(rev) is not int:
            raise RequestError("审阅状态、批注（最多 20000 字）或版本号无效")
        with self.write_lock(project), Store(self.pool(project).path) as store:
            try:
                return store.save_review(harness, kind, key, status, note, rev)
            except Conflict as exc:
                raise RequestError(str(exc), 409) from exc
            except ToolError as exc:
                raise RequestError(str(exc), 404 if "不存在" in str(exc) else 400) from exc


def _review(review, content):
    if review is None:
        return None
    from emt.consistency.inputs import value_signature
    same = review["artifact_signature"] == value_signature(content)
    return {**review, "consistent": same, "stale": not same}
