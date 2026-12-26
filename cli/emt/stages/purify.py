"""The review plan and its binding scan and Chinese cross-comparison roles (stage 7 review).

Plan ``purify:review`` (``python cli/emt.py review init``)::

    {"blocks": [...], "core": "rewrite:argon",
     "alternatives": ["rewrite:opus", "channel:t-argon"], "checks": {"residual": ...}}

Marks (docs/data-model.md) reference texts by id and never copy them:

* ``binding`` on ``row:<id>``: {rule, base, alternatives} with level clear | suspect | conflict;
* ``cross`` (class 1) on ``row:<id>``: {base, alternative, other} with level green | yellow | red.

The *base* of a row is the user's current decision if any, else the core track's text.
"""
from __future__ import annotations

from functools import cached_property

from emt.documents import guides
from emt.knowledge import view as knowledge_view
from emt.errors import ToolError
from emt.database import records, translations
from emt.database.project_lock import locked
from emt.stages import Command, Role, common

BINDING_LEVELS = ("clear", "suspect", "conflict")
COLORS = ("green", "yellow", "red")


class Purify:
    stage = "review"

    def __init__(self, store):
        self.store = store
        item = store.config_item(f"purify:{self.stage}")
        if item is None:
            raise ToolError(f"阶段 {self.stage} 尚未登记定稿计划（review init）")
        self.data = item["data"]

    def _cache(self):
        """Results shared within one operation; every write inside it drops them."""
        from emt.consistency.inputs import memo
        return memo(self.store, ("purify", self.stage), dict)

    @cached_property
    def blocks(self):
        """Plan blocks still in the source, in plan order."""
        active = {b["id"] for b in self.store.blocks()}
        return [b for b in self.data["blocks"] if b in active]

    def alternatives(self, block):
        return self.data.get("block_alternatives", {}).get(block, self.data["alternatives"])

    def rows(self, block):
        return [r for r in self.store.rows(block) if r.get("translatable", True)]

    def select_rows(self, block, rows=None):
        if block not in self.blocks:
            raise ToolError(f"{block} 不在本次范围内")
        ids = [r["id"] for r in self.rows(block)]
        if rows is None:
            return ids
        if not isinstance(rows, list) or not rows or not all(isinstance(r, str) and r for r in rows):
            raise ToolError("所选行须为非空的消息 ID 数组")
        chosen = set(rows)
        if len(chosen) != len(rows) or not chosen.issubset(ids):
            raise ToolError("所选行重复或不属于本块的可译消息")
        return [rid for rid in ids if rid in chosen]

    def texts(self, block):
        """{track: {row: text record}} for this block's alternatives."""
        cache = self._cache().setdefault("texts", {})
        if block not in cache:
            ids = [r["id"] for r in self.rows(block)]
            cache[block] = {t: records.current_texts(self.store, t, ids) for t in self.alternatives(block)}
        return cache[block]

    def core_track(self, block):
        """The track under review for one block: ``overrides[block]`` or the core."""
        return (self.data.get("overrides") or {}).get(block) or self.data["core"]

    def base(self, block):
        """{row: text record}: the user's current decision, else the block's core (or override) text."""
        cache = self._cache().setdefault("base", {})
        if block not in cache:
            cache[block] = self._base(block)
        return cache[block]

    def _base(self, block):
        ids = [r["id"] for r in self.rows(block)]
        language = translations.language_of(self.store)
        translations.prefetch(self.store, ids, language)
        decided = records.current_decisions(self.store, [f"row:{i}" for i in ids])
        core = records.current_texts(self.store, self.core_track(block), ids)
        # A sentence written directly in the sentence workflow outranks the block's track.
        written = {rid: current for rid in ids
                   if (current := translations._view(self.store, rid, language)["current"]) and current["track"].startswith("sentence:")}
        chosen = sorted({d["text"] for d in decided.values()} | {v["text"] for v in written.values()})
        texts = {}
        for start in range(0, len(chosen), 500):
            chunk = chosen[start:start + 500]
            texts.update((r["id"], dict(r)) for r in self.store.conn.execute(
                f"SELECT * FROM text WHERE id IN ({','.join('?' * len(chunk))})", chunk))
        out = {}
        for rid in ids:
            d = decided.get(f"row:{rid}")
            if d:
                out[rid] = texts[d["text"]]
            elif rid in written:
                out[rid] = texts[written[rid]["text"]]
            elif rid in core:
                out[rid] = core[rid]
        return out

    def bound_rules(self):
        cache = self._cache()
        if "bound_rules" not in cache:
            cache["bound_rules"] = {n: d for n, d in knowledge_view.View(self.store)._all("rule").items()
                                    if d.get("status") == "adopted" and (d.get("target") or {}).get("status") == "binding"}
        return cache["bound_rules"]

    def binding_rows(self):
        """[(rule id, rule, row id, block)] for every binding member inside the purify blocks.

        Blocks whose tags set ``binding_policy = ignore`` are exempt, as in the translation loops.
        """
        cache = self._cache()
        if "binding_rows" not in cache:
            cache["binding_rows"] = self._binding_rows()
        return cache["binding_rows"]

    def _binding_rows(self):
        from emt.documents.guides import binding_ignored
        rules = self.bound_rules()
        members = {m["id"] for rule in rules.values() for m in rule.get("members", []) if isinstance(m, dict) and "id" in m}
        homes = set(self.store.row_blocks(members).values())
        located = {}
        for b in self.blocks:
            if b in homes and not binding_ignored(self.store, b):
                located.update((r["id"], b) for r in self.rows(b))
        return [(n, rule, m["id"], located[m["id"]]) for n, rule in sorted(rules.items())
                for m in rule.get("members", []) if isinstance(m, dict) and m.get("id") in located]

    def _ruled_items(self):
        cache = self._cache()
        if "ruled_items" not in cache:
            prefix = f"purifyrule:{self.stage}:"
            cache["ruled_items"] = {i["key"][len(prefix):]: i for i in self.store.knowledge_items(prefix)}
        return cache["ruled_items"]

    def ruled(self, rule, row):
        item = self._ruled_items().get(rule)
        if item and "members" in item["data"]:
            from emt.database.dependencies import binding_value
            from emt.consistency.inputs import source_signature as ref
            member = item["data"]["members"].get(row)
            return bool(member and member["ref"] == binding_value(self.bound_rules().get(rule, {}), row)
                        and member.get("source_signature") == ref(self.store, row))
        return False

    def _alt_signature(self, block, rid):
        from emt.consistency.inputs import value_signature
        texts = self.texts(block)
        return value_signature({t: texts[t][rid]["body"] for t in self.alternatives(block) if rid in texts[t]})

    def binding_issues(self, rows=None):
        """Unsettled bindings keyed by message ID (which may itself contain colons)."""
        if rows is not None and not rows:
            return {}
        from emt.database.dependencies import binding_value
        cache = self._cache()
        if "binding_marks" not in cache:
            grouped = {}
            for m in records.current_marks(self.store, "binding"):
                grouped.setdefault((m["refs"].get("rule"), m["anchor"][4:]), []).append(m)
            cache["binding_marks"] = grouped
        marks = cache["binding_marks"]
        problems = {}
        for n, rule, rid, block in self.binding_rows():
            if rows is not None and rid not in rows:
                continue
            row_marks = marks.get((n, rid))
            base = self.base(block).get(rid)
            if not row_marks:
                problems.setdefault(rid, []).append(f"{rid}: 规则 {n} 尚未扫描")
                continue
            bval = binding_value(rule, rid)
            def _fresh(m):
                refs = m["refs"]
                if not records.mark_consistent(self.store, m, base):
                    return False
                if "binding" in refs and refs["binding"] != bval:
                    return False
                if "alternatives_signature" in refs and refs["alternatives_signature"] != self._alt_signature(block, rid):
                    return False
                return True
            if any(not _fresh(m) for m in row_marks):
                problems.setdefault(rid, []).append(f"{rid}: 规则 {n} 的扫描依据已变化")
            elif (any(m["level"] != "clear" for m in row_marks) or base is None
                  or rule["target"]["text"] not in base["body"]) and not self.ruled(n, rid):
                worst = next((m["level"] for m in row_marks if m["level"] == "conflict"),
                             next((m["level"] for m in row_marks if m["level"] != "clear"), row_marks[-1]["level"]))
                problems.setdefault(rid, []).append(f"{rid}: 规则 {n} 为 {worst}，或现选文字未含定文，需要用户裁决")
        return problems

    def binding_problems(self, rows=None):
        return [problem for issues in self.binding_issues(rows).values() for problem in issues]


def purify_of(ctx):
    return Purify(ctx.store)


def labeled(label, text):
    """``label：text`` with continuation lines indented, as in the block listings; None reads as （无）."""
    first, *rest = ("（无）" if text is None else text).split("\n")
    return "\n".join([f"{label}：{first}", *(f"    {line}" for line in rest)])


def scope_flags(block=None, rows=None):
    return "".join([f" --block {block}" if block else "", *(f" --row {r}" for r in rows or [])])


def reply_text(data, accepted):
    """The text of a submission reply: ``accepted(data)`` when it passed, else its problems."""
    if not data["accepted"]:
        return "未入库，按下列问题修订后重交：\n" + common.problems_text(data["problems"])
    return accepted(data)


def row_problems(rows, fields, key, expected, label, complete=True):
    """Problems of submitted mark rows: exactly ``fields`` (the key fields are strings), each key once and
    expected, a valid ``status``/``color`` and a reason; with ``complete``, every expected key present."""
    level = "status" if "status" in fields else "color"
    levels = BINDING_LEVELS if level == "status" else COLORS
    name = lambda k: "|".join(k) if isinstance(k, tuple) else k
    problems, seen = [], set()
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or set(r) != set(fields) or not all(
                isinstance(r[f], str) for f in fields if f not in (level, "reason")):
            problems.append(f"rows[{i}] 必须恰好是 {{{', '.join(fields)}}}")
            continue
        k = key(r)
        if k not in expected or k in seen:
            problems.append(f"rows[{i}]: {name(k)} 不是{label}或重复")
        seen.add(k)
        if r[level] not in levels:
            problems.append(f"rows[{i}]: {level} 只能是 {', '.join(levels)}")
        if not isinstance(r["reason"], str) or not r["reason"].strip():
            problems.append(f"rows[{i}]: reason 必须写明依据")
    if complete:
        problems += [f"缺少 {name(k)}" for k in sorted(set(expected) - seen)]
    return problems


# ---- binding role ----------------------------------------------------------------

def binding_scope(p, args):
    block, rows = getattr(args, "block", None), getattr(args, "row", None)
    if block is None and rows is not None:
        raise ToolError("指定行时必须提供 --block")
    return set(p.select_rows(block, rows)) if block is not None else None


def binding_packet(ctx, args):
    p = purify_of(ctx)
    scope = binding_scope(p, args)
    members = [m for m in p.binding_rows() if scope is None or m[2] in scope]
    texts = {b: p.texts(b) for b in {m[3] for m in members}}
    out = []
    for n, rule, rid, block in members:
        base = p.base(block).get(rid)
        out.append({"rule": n, "id": rid, "block": block, "target": rule["target"]["text"],
                    "core": base["body"] if base else None,
                    "alternatives": {t: texts[block][t][rid]["body"] for t in p.alternatives(block) if rid in texts[block][t]}})
    briefing = {b: items for b in sorted({r["block"] for r in out}) if (items := guides.for_context(ctx, b))}
    flags = scope_flags(getattr(args, "block", None), getattr(args, "row", None))
    return {"rows": out, "briefing": briefing, "submit": f"python ./{ctx.stage.command}.py submit <文件>{flags}"}


def binding_packet_text(data):
    out = [f"# 定文扫描（{len(data['rows'])} 个成员）"]
    for block, items in data["briefing"].items():
        out.append(f"# 翻译指导 · {block}\n\n" + guides.brief_text({"briefing": items}))
    rule = None
    for r in data["rows"]:
        if r["rule"] != rule:
            rule = r["rule"]
            out.append(f"## 规则 {rule}\n\n" + labeled("定文", r["target"]))
        out.append("\n".join([f"### {r['id']}（{r['block']}）", labeled("现选", r["core"]),
                              *(labeled(f"备选 {t}", body) for t, body in r["alternatives"].items())]))
    if not data["rows"]:
        out.append("（范围内没有带定文的成员）")
    out.append('交稿格式：{"rows":[{"rule":"…","id":"…","status":"clear|suspect|conflict","reason":"…"}]}\n'
               f"交稿命令：{data['submit']}")
    return "\n\n".join(out)


def binding_submit(ctx, args):
    from emt.database.dependencies import binding_value
    data = common.read_submission(ctx, args.file)
    if not isinstance(data, dict) or set(data) != {"rows"} or not isinstance(data["rows"], list):
        raise ToolError('文件必须是 {"rows": [{"rule", "id", "status", "reason"}]}')
    with locked(ctx.store.path):
        p = purify_of(ctx)
        scope = binding_scope(p, args)
        expected = {(n, rid): (rule, block) for n, rule, rid, block in p.binding_rows() if scope is None or rid in scope}
        problems = row_problems(data["rows"], ("rule", "id", "status", "reason"), lambda r: (r["rule"], r["id"]),
                                expected, "本次扫描的成员")
        if problems:
            return {"accepted": False, "problems": problems}, 1
        marks = []
        for r in data["rows"]:
            rule, block = expected[(r["rule"], r["id"])]
            base = p.base(block).get(r["id"])
            texts = p.texts(block)
            refs = {"rule": r["rule"], "base": base["id"] if base else None,
                    "binding": binding_value(rule, r["id"]),
                    "alternatives": {t: texts[t][r["id"]]["id"] for t in p.alternatives(block) if r["id"] in texts[t]},
                    "alternatives_signature": p._alt_signature(block, r["id"])}
            if base is None:
                refs["base_signature"] = ""
            marks.append({"anchor": f"row:{r['id']}", "level": r["status"], "reason": r["reason"], "refs": refs})
        records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"], marks, "binding",
                          sorted({m["anchor"] for m in marks}), ctx.actor)
    return {"accepted": True, "rows": len(marks)}


def binding_submit_text(data):
    return reply_text(data, lambda d: f"已入库 {d['rows']} 个成员的定文扫描")


# ---- cross role ------------------------------------------------------------------

def cross_packet(ctx, args):
    p = purify_of(ctx)
    if args.block not in p.blocks:
        raise ToolError(f"{args.block} 不在本次范围内")
    base = p.base(args.block)
    texts = p.texts(args.block)
    order = [r["id"] for r in p.rows(args.block)]
    chosen = set(p.select_rows(args.block, getattr(args, "row", None)))
    pairs = []
    for i, rid in enumerate(order):
        if rid not in chosen:
            continue
        for alt in p.alternatives(args.block):
            if rid in texts[alt] and rid in base:
                pairs.append({"id": rid, "alternative": alt, "base": base[rid]["body"], "other": texts[alt][rid]["body"],
                              "before": base.get(order[i - 1], {}).get("body") if i else None,
                              "after": base.get(order[i + 1], {}).get("body") if i + 1 < len(order) else None})
    flags = scope_flags(rows=getattr(args, "row", None))
    return {"block": args.block, "briefing": guides.for_context(ctx, args.block), "pairs": pairs, "order": order,
            "submit": f"python ./{ctx.stage.command}.py submit <文件>{flags}"}


def cross_packet_text(data):
    out = [f"# 译本比对 {data['block']}（{len(data['pairs'])} 对）"]
    if data["briefing"]:
        out.append("# 翻译指导\n\n" + guides.brief_text(data))
    # Neighbours are positions in the block, never inferred from equal text. Overlapping
    # windows and multiple alternatives share a single copy of each selected translation.
    by_row = {}
    for pair in data["pairs"]:
        by_row.setdefault(pair["id"], []).append(pair)
    order = data["order"]
    last = None
    for i, rid in enumerate(order):
        if pairs := by_row.get(rid):
            section = "\n".join([f"## {rid}", labeled("现选", pairs[0]["base"]),
                                 *(labeled(f"备选 {p['alternative']}", p["other"]) for p in pairs)])
        elif i and order[i - 1] in by_row:
            section = labeled(f"仅语境 {rid}", by_row[order[i - 1]][0]["after"])
        elif i + 1 < len(order) and order[i + 1] in by_row:
            section = labeled(f"仅语境 {rid}", by_row[order[i + 1]][0]["before"])
        else:
            continue
        if last is not None and i > last + 1:
            out.append("……")
        out.append(section)
        last = i
    if not data["pairs"]:
        out.append("（范围内没有可比的配对）")
    out.append(f'交稿格式：{{"block":"{data["block"]}","rows":[{{"id":"…","alternative":"…","color":"green|yellow|red","reason":"…"}}]}}\n'
               f"交稿命令：{data['submit']}")
    return "\n\n".join(out)


def block_args(parser):
    parser.add_argument("block")


def cross_packet_args(parser):
    block_args(parser)
    parser.add_argument("--row", action="append")


def binding_args(parser):
    parser.add_argument("--block")
    parser.add_argument("--row", action="append")


def binding_submit_args(parser):
    file_args(parser)
    binding_args(parser)


def cross_submit_args(parser):
    file_args(parser)
    parser.add_argument("--row", action="append")


def cross_submit(ctx, args):
    data = common.read_submission(ctx, args.file)
    with locked(ctx.store.path):
        p = purify_of(ctx)
        if (not isinstance(data, dict) or set(data) != {"block", "rows"} or data["block"] not in p.blocks
                or not isinstance(data["rows"], list)):
            raise ToolError('文件必须是 {"block": "<块>", "rows": [{"id", "alternative", "color", "reason"}]}')
        block = data["block"]
        base, texts = p.base(block), p.texts(block)
        chosen = set(p.select_rows(block, getattr(args, "row", None))).intersection(base)
        expected = {(rid, alt) for rid in chosen for alt in p.alternatives(block) if rid in texts[alt]}
        problems = row_problems(data["rows"], ("id", "alternative", "color", "reason"), lambda r: (r["id"], r["alternative"]),
                                expected, "待比的配对")
        if problems:
            return {"accepted": False, "problems": problems}, 1
        marks = [{"anchor": f"row:{r['id']}", "level": r["color"], "reason": r["reason"],
                  "refs": {"base": base[r["id"]]["id"], "alternative": r["alternative"], "other": texts[r["alternative"]][r["id"]]["id"]}}
                 for r in data["rows"]]
        records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"], marks, "cross",
                          [f"row:{rid}" for rid in chosen], ctx.actor)
    return {"accepted": True, "pairs": len(marks)}


def cross_submit_text(data):
    return reply_text(data, lambda d: f"已入库 {d['pairs']} 对比对")


def file_args(parser):
    parser.add_argument("file")


def roles():
    return {
        "binding": Role("rebind", "定文扫描", {
            "brief": common.COMMANDS["brief"],
            "packet": Command("定文成员：支持按块或指定行扫描", binding_packet, binding_args, binding_packet_text),
            "submit": Command('按 packet 的范围提交定文扫描', binding_submit, binding_submit_args, binding_submit_text)}),
        "cross": Role("crosscheck", "译本比对", {
            "brief": common.COMMANDS["brief"],
            "packet": Command("比较本块或指定行的译本与前后语境", cross_packet, cross_packet_args, cross_packet_text),
            "submit": Command('提交一块的比对 {"block", "rows": [{"id", "alternative", "color", "reason"}]}', cross_submit,
                              cross_submit_args, cross_submit_text)}),
    }

