"""The stage-5 translation loop.

Configuration is ``config/loop/translate.json`` (``python cli/emt.py loop init`` / ``loop add-blocks``)::

    {"tasks": [{"id", "block", "label", "risks"}], "checks": {"residual": "<regex>"},
     "channels": {"<harness>": {"model": "", "allowed_tags": [...] | null, "only_tags": [...] | null}},
     "confirmed": {"<block>": {...}}}          # blocks already settled by the user's decisions

A channel's translation is its ``channel:<harness>`` texts. Progress is recomputed from those texts,
the board and effective input hashes; nothing about progress is stored.
"""
from __future__ import annotations

from functools import cached_property

from emt.consistency.inputs import block_data, memo, value_signature, with_origins
from emt.documents import guides
from emt.errors import Conflict, ToolError
from emt.database import records
from emt.database.translations import language_of
from emt.consistency.status import visibility_problems
from emt.validation.translations import check_rows

STANCE_OK = ("agree", "applied")


def track(hid):
    return f"channel:{hid}"


def story_lines(store):
    """{active block: its story line}: None for the original work, else the adapted edition it belongs to."""
    blocks = memo(store, "source_blocks", store.blocks)
    return memo(store, "story_lines", lambda: {b["id"]: b.get("edition") for b in blocks})


def _block_order(store):
    blocks = memo(store, "source_blocks", store.blocks)
    return memo(store, "source_block_order", lambda: {b["id"]: i for i, b in enumerate(blocks)})


class Loop:
    stage = "translate"

    def __init__(self, store):
        self.store = store
        item = store.config_item("loop:translate")
        self.config = item["data"] if item else None

    @property
    def configured(self):
        return self.config is not None

    def require(self):
        if not self.configured:
            raise ToolError(f"阶段 {self.stage} 尚未登记翻译循环（python cli/emt.py loop init）")
        return self

    @cached_property
    def tasks(self):
        active = story_lines(self.store)
        return [t for t in self.config["tasks"] if t["block"] in active]

    @cached_property
    def blocks(self):
        return [t["block"] for t in self.tasks]

    @cached_property
    def _block_set(self):
        return set(self.blocks)

    def admission_problems(self, blocks=None, *, use_index=True):
        if blocks is None:
            blocks = self.blocks if self.configured else []
        lines = story_lines(self.store)
        editions = frozenset({None} | {lines[b] for b in blocks if b in lines})
        return visibility_problems(self.store, editions, use_index=use_index)

    def require_admission(self, blocks=None):
        problems = self.admission_problems(blocks)
        if problems:
            raise ToolError("翻译准入失败，请先核对原文的前置视野和独立入口。\n" + "\n".join(problems))

    def confirmed(self):
        return memo(self.store, ("loop.confirmed", self.stage), self._confirmed)

    def _confirmed(self):
        configured = self.config.get("confirmed") or {}
        if not configured:
            return {}
        by_block = {}
        all_anchors = []
        blocks = list(configured)
        for start in range(0, len(blocks), 500):
            chunk = blocks[start:start + 500]
            for r in self.store.conn.execute(
                    f"SELECT id,block FROM row WHERE active AND translatable AND block IN ({','.join('?' * len(chunk))})",
                    chunk):
                by_block.setdefault(r["block"], []).append(r["id"])
                all_anchors.append(f"row:{r['id']}")
        decided = records.current_decisions(self.store, all_anchors) if all_anchors else {}
        return {b: value for b, value in configured.items()
                if (ids := by_block.get(b)) and all(f"row:{r}" in decided for r in ids)}

    def channel(self, hid):
        return (self.config.get("channels") or {}).get(hid)

    def retranslation_results(self, block):
        """Current results that can be withdrawn and sent back through this loop."""
        if not self.configured or block not in self._block_set or block in self.confirmed():
            return {}
        texts = records.block_channel_results(self.store, block, language_of(self.store))
        return {h["id"]: ids for h in self.store.harnesses()
                if h["stage"] == self.stage and h["status"] == "active" and self.channel(h["id"]) is not None
                and (ids := texts.get(track(h["id"]))) and self.accepts(h["id"], block) == "translate"}

    def retranslate(self, hid, block, expected):
        with self.store.tx("user", records.WITHDRAWAL, block, {"channel": hid}):
            ids = self.retranslation_results(block).get(hid)
            if expected is not None and (not ids or expected != value_signature(ids)):
                raise Conflict("当前译文或通道安排已变化，请刷新后再重翻")
            if not ids:
                raise ToolError("该通道没有可重翻的译文，请检查翻译计划、通道状态和定稿范围")
            records.withdraw_texts(self.store, ids)
        return {"block": block, "channel": hid, "withdrawn": len(ids)}

    # ---- tags ---------------------------------------------------------------

    def can_read(self, hid, block):
        """Content-tag permissions apply to both assignment and context."""
        if block not in story_lines(self.store):
            return False
        allowed = (self.channel(hid) or {}).get("allowed_tags")
        if allowed is None:
            return True
        def check():
            defs = guides.tagdefs(self.store)
            # Only character tags are inferred from speakers. Content tags always come from the entry.
            tags = memo(self.store, ("registered_tags", block), lambda: guides.tag_entry(self.store, block).get("tags", []))
            return all(t in allowed or t not in defs or defs[t].get("kind", "content") != "content" for t in tags)
        return memo(self.store, ("loop.can_read", hid, block), check)

    def accepts(self, hid, block):
        """translate | skipped | context for one channel and block."""
        if not self.can_read(hid, block):
            return "skipped"
        spec = self.channel(hid) or {}
        if block in spec.get("context_blocks", ()):
            return "context"
        only = spec.get("only_tags")
        if only and not set(only).intersection(guides.block_tags(self.store, block)):
            return "context"
        return "translate"

    # ---- rows, staleness ----------------------------------------------------

    def rows(self, block):
        return [r for r in self.store.rows(block) if r.get("translatable", True)]

    # ---- board --------------------------------------------------------------

    def items(self):
        return memo(self.store, ("loop.items", self.stage), lambda: records.board_items(self.store, self.stage))

    def _board_messages(self):
        def load():
            grouped = {}
            ids = [i["id"] for i in self.items()]
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                for r in self.store.conn.execute(
                        f"SELECT * FROM board_message WHERE item IN ({','.join('?' * len(chunk))}) ORDER BY id", chunk):
                    grouped.setdefault(r["item"], []).append(dict(r))
            return grouped
        return memo(self.store, ("board.messages.all", self.stage), load)

    def stance(self, item, hid):
        """The channel's latest stance message on the item's current content, or None."""
        messages = self._board_messages().get(item["id"], ())
        for m in reversed(messages):
            if m["author"] == hid and m["kind"] in ("agree", "applied", "object"):
                return m["kind"] if m.get("item_signature") == records.board_signature(item) else None
        return None

    def persistence(self, item):
        p = item["data"].get("persist") or {}
        return p if p.get("item_signature") == records.board_signature(item) else {"state": "pending"}

    def blocked(self, block):
        anchors = memo(self.store, ("loop.blocking", self.stage), lambda: {
            i["anchor"] for i in self.items() if i["status"] == "open" and i["blocking"]})
        return f"block:{block}" in anchors

    # ---- progress -----------------------------------------------------------

    def block_state(self, hid, block):
        return memo(self.store, ("loop.block_state", self.stage, hid, block), lambda: self._block_state(hid, block))

    def _block_state(self, hid, block):
        if block in self.confirmed():
            return {"block": block, "state": "confirmed"}
        accept = self.accepts(hid, block)
        if accept != "translate":
            return {"block": block, "state": accept}
        from emt.consistency.status import stale_text_rows
        rows = self.store.conn.execute(
            "SELECT r.id,t.id FROM row r LEFT JOIN text t ON t.row=r.id AND t.track=? AND t.language=? "
            f"AND {records.CURRENT_TEXT} WHERE r.block=? AND r.active AND r.translatable ORDER BY r.ord",
            (track(hid), language_of(self.store), block))
        heads, missing = {}, 0
        for rid, tid in rows:
            if tid is None:
                missing += 1
            else:
                heads[rid] = tid
        stale = stale_text_rows(self.store, block, heads)
        state = "passed" if not missing and not stale else ("stale" if not missing else "pending")
        return {"block": block, "state": state, "missing": missing, "stale": stale}

    def progress(self, hid):
        """Each task's state for one channel, which block is current, and the mode."""
        return memo(self.store, ("loop.progress", self.stage, hid), lambda: self._progress(hid))

    def _progress(self, hid, state_for=None):
        """Tasks open in order along each story line (the original work, each adapted edition); the current
        block is the first open task still to do, in task order."""
        states, current, opened, lines = [], None, [], set()
        line_of = story_lines(self.store)
        state_for = state_for or self.block_state
        for task in self.tasks:
            s = dict(state_for(hid, task["block"]))  # the memoized block state is shared
            line = line_of.get(task["block"])
            if line not in lines:
                opened.append(task["block"])
                if s["state"] in ("pending", "stale"):
                    if self.blocked(task["block"]):
                        s["state"] = "blocked"
                    else:
                        lines.add(line)
                        current = current or task["block"]
            states.append({**task, **s})
        mode = "verify" if current is None else "translate"
        return {"channel": hid, "current": current, "mode": mode,
                "opened": opened, "tasks": states}

    def progress_summary(self, channels):
        """Count current submitted rows. Term indicators come solely from recorded substitutions."""
        blocks = self.blocks
        if not channels or not blocks:
            return {hid: self._progress(hid) for hid in channels}
        language = language_of(self.store)
        counts, submissions = {}, {}
        for start in range(0, len(blocks), 400):
            chunk = blocks[start:start + 400]
            scope = f"r.active AND r.translatable AND r.block IN ({','.join('?' * len(chunk))})"
            counts.update(self.store.conn.execute(
                f"SELECT r.block,count(*) FROM row r WHERE {scope} GROUP BY r.block", chunk))
            for block, channel, n, flagged in self.store.conn.execute(
                f"SELECT r.block,t.track,COUNT(DISTINCT r.id),MAX(p.text_id IS NOT NULL) FROM row r JOIN text t ON t.row=r.id "
                f"LEFT JOIN term_positions p ON p.text_id=t.id WHERE {scope} AND t.language=? AND t.track GLOB 'channel:*' AND {records.CURRENT_TEXT} "
                "GROUP BY r.block,t.track", [*chunk, language]):
                submissions[channel, block] = n, bool(flagged)

        confirmed = self.confirmed()
        def state_for(hid, block):
            state = "confirmed" if block in confirmed else self.accepts(hid, block)
            n, flagged = submissions.get((track(hid), block), (0, False))
            submitted = n == counts.get(block, 0)
            if state == "translate":
                state = "submitted" if submitted else "pending"
            return {"block": block, "state": state, "submitted": submitted and state not in ("skipped", "context"),
                    "has_substitutions": flagged}
        return {hid: self._progress(hid, state_for) for hid in channels}

    def _visible(self, block):
        return set((block_data(self.store, block) or {}).get("visible") or []) | {block}

    def horizon(self, hid, block):
        """Permitted story context, in source order with the current block last."""
        def build():
            if not self.can_read(hid, block):
                return []
            order = _block_order(self.store)
            earlier = [b for b in self._visible(block) if b != block and b in order and self.can_read(hid, b)]
            earlier.sort(key=order.__getitem__)
            return earlier + [block]
        return memo(self.store, ("loop.horizon", hid, block), build)

    def knowing(self, hid, block):
        """Visibility gates may name adapted blocks' originals, which must also be permitted."""
        return memo(self.store, ("loop.knowing", hid, block), lambda: {
            b for b in with_origins(self.store, self.horizon(hid, block)) if self.can_read(hid, b)})

    def seen(self, hid):
        """Permitted opened tasks and the readable context those tasks make available."""
        def build():
            found = set()
            for block in self.progress(hid)["opened"]:
                if self.can_read(hid, block):
                    found.update(self._visible(block))
            return {b for b in found if self.can_read(hid, b)}
        return memo(self.store, ("loop.seen", hid), build)

    # ---- checks -------------------------------------------------------------

    def check(self, block, items):
        """(problems, signals) for a channel's whole-block translation [{id, target, source_signature, input_signature, note?}]."""
        return check_rows(self.store, self.rows(block), items,
                          (self.config.get("checks") or {}).get("residual"), guides.binding_ignored(self.store, block), require_source=True)

    # ---- convergence ----------------------------------------------------------

    def translation_problems(self, channels, *, row_details=False):
        problems = []
        for task in self.tasks:
            b = task["block"]
            if b in self.confirmed():
                continue
            takers = [h for h in channels if self.accepts(h, b) == "translate"]
            if not takers:
                problems.append(f"{b}: 没有通道接这一块")
            for h in takers:
                s = self.block_state(h, b)
                if s["state"] != "passed":
                    if row_details:
                        if s.get("missing"):
                            ids = [row["id"] for row in self.rows(b)]
                            texts = records.current_texts(self.store, track(h), ids)
                            problems.append(f"{h} · {b} 缺少初翻：{'、'.join(rid for rid in ids if rid not in texts)}")
                        if s.get("stale"):
                            problems.append(f"{h} · {b} 待复核：{'、'.join(s['stale'])}")
                    else:
                        problems.append(f"{h} {b}: {s['state']}（缺 {s.get('missing', 0)} 行，待复核 {len(s.get('stale', []))} 行）")
        return problems

    def review_items_in_scope(self):
        blocks = self._block_set
        for item in self.items():
            block = item["anchor"].split(":", 1)[1] if item["anchor"].startswith("block:") else None
            if block and block not in blocks:
                continue  # an item on a block outside this loop's tasks
            yield item, block

    def handoff_problems(self, channels):
        problems = self.translation_problems(channels, row_details=True)
        problems.extend(f"审核区 #{item['id']} 待处理：{item['title']}"
                        for item, _ in self.review_items_in_scope() if item["status"] == "open")
        return problems

    def convergence(self, channels):
        if problems := self.admission_problems():
            return problems
        problems = self.translation_problems(channels)
        for item, block in self.review_items_in_scope():
            name = f"条目 {item['id']}"
            if item["status"] == "open":
                problems.append(f"{name}: 仍未决")
                continue
            if item["status"] != "resolved":
                continue
            p = self.persistence(item)
            if p.get("state") not in ("done", "local"):
                problems.append(f"{name}: 共识去向未落实（{p.get('state')}）")
            for h in channels:
                if block and (block in self.confirmed() or self.accepts(h, block) != "translate"):
                    continue
                if self.stance(item, h) not in STANCE_OK:
                    problems.append(f"{name}: 通道 {h} 尚未对当前内容表态同意或已落实")
        return problems


def visible_board(loop, seen):
    """Board items a channel may see: anchored to a block it has seen (or to no block)."""
    out = []
    for item in loop.items():
        anchor = item["anchor"]
        block = anchor.split(":", 1)[1] if anchor.startswith("block:") else None
        if block is None or block in seen:
            out.append(item)
    return out
