"""Current shared knowledge, harness inclusion, reconciliation and echo discovery."""
from __future__ import annotations

import re

from emt import stages
from emt.consistency.inputs import cached, memo, value_signature
from emt.database.store import ORIGINAL_BLOCK
from emt.knowledge.view import live

KINDS = ("term", "world", "rule", "synopsis")
CATEGORIES = ("agreed", "single_verified", "dropped", "user_ruling", "unresolved")
AGENT_CATEGORIES = ("agreed", "single_verified", "dropped")


def ruling_signatures(rulings):
    return {name: value_signature(item["data"]) for name, item in rulings.items()}


# ---- harness work ------------------------------------------------------------

class Harnesses:
    """Admitted reading/rules submissions and their completion state."""

    def __init__(self, store):
        self.store = store

    def check(self, reg):
        """(included, problems) of one harness from its admission results."""
        return memo(self.store, ("harness.check", reg["id"]), lambda: self._check(reg))

    def _check(self, reg):
        stage = stages.for_harness(reg)
        ctx = stages.Context(None, None, self.store, reg, stage)
        problems = []
        for a in self.store.artifacts(reg["id"], content=False):
            problems += [f"{a['kind']}/{a['key']}: {p}" for p in a["problems"]]
        status = stage.commands["status"].run(ctx, None)
        admitted = self.store.conn.execute("SELECT 1 FROM work_admission WHERE harness=?", (reg["id"],)).fetchone()
        if not status["complete"] and not admitted:
            problems.append("本阶段交付未齐：" + "；".join(status.get("missing") or ["梗概或 world 未齐"]))
        return reg["status"] == "active" and not problems, problems

    def items(self, kind, harness=None):
        """[{harness, included, problems, items: [{key, ...}]}] for world|consistency|style|reading."""
        return memo(self.store, ("harness.items", kind, harness), lambda: self._items(kind, harness))

    def _items(self, kind, harness):
        stage = "reading" if kind in ("world", "reading") else "rules"
        result = []
        for reg in self.store.harnesses():
            if reg["stage"] != stage or harness is not None and reg["id"] != harness:
                continue
            included, problems = self.check(reg)
            items = []
            submissions = []
            for a in self.store.artifacts(reg["id"], kind):
                c = a["content"]
                submission = {"id": a["id"], "kind": kind, "key": a["key"]}
                submissions.append(submission)
                if kind == "reading":
                    items.append({"key": f"{reg['id']}:{a['key']}", "block": a["key"], "data": c})
                elif kind == "world":
                    items += [{"key": f"{reg['id']}:{a['key']}#{i}", "topic": a["key"], "title": c["title"], "data": e}
                              for i, e in enumerate(c["entries"])]
                else:
                    field = "rules" if kind == "consistency" else "entries"
                    extra = {"type": c["type"]} if kind == "consistency" else {"kind": c["kind"], "subject": c["subject"]}
                    if not c[field]:
                        submission["empty"] = {**extra, "empty_reason": c["empty_reason"], "evidence": c["evidence"]}
                    items += [{"key": f"{reg['id']}:{e['id']}", "topic": a["key"], **extra, "data": e} for e in c[field]]
            result.append({"harness": reg["id"], "included": included, "problems": problems,
                           "submissions": submissions, "items": items})
        return result

    def keys(self):
        """{source key: included} over every kind."""
        found = {}
        for kind in ("world", "consistency", "style", "reading"):
            for h in self.items(kind):
                found.update((i["key"], h["included"]) for i in h["items"])
        return found


def shared(store, key):
    """Whether ``key`` names a current shared entry: a knowledge entry, or a guide (``guide:<file>``)."""
    if key.startswith("guide:"):
        from emt.documents import guides
        return any(g["file"] == key[len("guide:"):] for g in guides.manifest(store)["guides"])
    return store.knowledge_item(key) is not None


def reconcile(ctx, harnesses):
    """Where every included harness item went, and whether the shared entries are backed by rulings."""
    store = ctx.store
    keys = harnesses.keys()
    rulings = {n: {**i["data"], "by": "user" if i["by"] == "user" else "agent"} for n, i in live(store, "ruling").items()}
    rules = live(store, "rule")
    problems = []
    registered = set()
    for n, r in rulings.items():
        cited = list(r.get("sources", [])) + [c.get("source") for c in r.get("candidates", [])]
        registered.update(cited)
        for s in cited:
            if s not in keys:
                problems.append(f"ruling:{n}: 来源 {s} 不存在")
            elif not keys[s] and r["category"] != "dropped":
                problems.append(f"ruling:{n}: 采纳了未纳入 harness 的条目 {s}")
        product = r.get("product")
        if product is not None and not shared(store, product):
            problems.append(f"ruling:{n}: product {product} 不是现有共享条目")
    reading_keys = {i["key"] for h in harnesses.items("reading") for i in h["items"]}
    for s, included in keys.items():
        if included and s not in registered and s not in reading_keys:
            problems.append(f"未登记去向: {s}")
    by_product = {}
    for n, r in rulings.items():
        by_product.setdefault(r.get("product"), []).append(r)
    for name, item in rules.items():
        d = item["data"]
        for s in d.get("sources", []):
            if s not in keys:
                problems.append(f"rule:{name}: 来源 {s} 不存在")
            elif not keys[s]:
                problems.append(f"rule:{name}: 采纳了未纳入 harness 的条目 {s}")
        backing = by_product.get(f"rule:{name}", [])
        if not backing:
            problems.append(f"rule:{name}: 没有登记决定")
        unresolved = any(r["category"] == "unresolved" for r in backing)
        if (d.get("status") == "unresolved") != unresolved:
            problems.append(f"rule:{name}: status 与决定的 unresolved 不对应")
        if (d.get("target") or {}).get("status") == "binding" and not any(
                r["category"] == "user_ruling" and r.get("by") == "user" for r in backing):
            problems.append(f"rule:{name}: binding 定文没有用户裁定")
    for name, item in live(store, "synopsis").items():
        for s in item["data"].get("sources", []):
            if s not in keys:
                problems.append(f"synopsis:{name}: 来源 {s} 不存在")
            elif not keys[s]:
                problems.append(f"synopsis:{name}: 采纳了未纳入 harness 的梗概 {s}")
    counts = {c: sum(r["category"] == c for r in rulings.values()) for c in CATEGORIES}
    return {"problems": problems, "rulings": counts,
            "sources": {"total": sum(1 for s, i in keys.items() if i and s not in reading_keys),
                        "registered": sum(1 for s, i in keys.items() if i and s in registered and s not in reading_keys)}}


# ---- echoes ------------------------------------------------------------------

PUNCT = re.compile(r"[\s「」『』（）()《》〈〉【】“”\"'、，,…‥・ー―—～~]+")
# Whole message, sentences, and quoted clauses are each candidate echo units.
SPLIT = re.compile(r"(?<=[。！？!?])|[\n「」『』]")


def echoes(store, harnesses, min_chars=4, max_rows=50, cross_block=False):
    """Sentences repeated verbatim across rows, and which rules (shared or private) cover them."""
    groups = {}
    # Edition rows retell original rows; repeating them is adaptation, not an echo to rule on.
    for r in store.conn.execute("SELECT r.id, r.block, r.text FROM row r JOIN block b ON b.id = r.block WHERE r.active AND b.active "
                                f"AND r.block IN (SELECT id FROM block WHERE {ORIGINAL_BLOCK}) ORDER BY b.ord, r.ord"):
        units = {PUNCT.sub("", u) for u in [r["text"], *SPLIT.split(r["text"])]}
        for unit in units:
            if len(unit) >= min_chars:
                groups.setdefault(unit, []).append((r["id"], r["block"]))
    covered = {}
    for name, item in live(store, "rule").items():
        if item["data"].get("type") == "exact_repetition":
            for m in item["data"].get("members", []):
                covered.setdefault(m.get("id"), set()).add(f"rule:{name}")
    for h in harnesses.items("consistency"):
        for i in h["items"]:
            if i["type"] == "exact_repetition":
                for m in i["data"].get("members", []):
                    covered.setdefault(m.get("id"), set()).add(i["key"])
    result, common = [], 0
    for unit, members in groups.items():
        rows = sorted({m[0] for m in members})
        if len(rows) < 2:
            continue
        blocks = sorted({m[1] for m in members})
        if cross_block and len(blocks) < 2:
            continue
        if len(rows) > max_rows:
            common += 1
            continue
        by = sorted(set().union(*(covered.get(r, set()) for r in rows)))
        result.append({"text": unit, "rows": rows, "blocks": blocks, "covered_by": by})
    # Longer units first; drop a unit whose rows equal a longer covering unit's rows.
    result.sort(key=lambda g: (-len(g["text"]), g["rows"]))
    seen, unique = set(), []
    for g in result:
        if tuple(g["rows"]) in seen:
            continue
        seen.add(tuple(g["rows"]))
        unique.append(g)
    return {"groups": unique, "filtered_common": common,
            "uncovered": sum(1 for g in unique if not g["covered_by"])}


# ---- current consistency -----------------------------------------------------


@cached
def status(store):
    from emt.database.dependencies import stale
    items=[i for prefix in KINDS for i in store.knowledge_items(prefix+":")]
    return {"items":len(items),"consistent":all(not stale(store,f"knowledge:{i['key']}",i["rev"]) for i in items)}


