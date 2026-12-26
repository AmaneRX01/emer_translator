"""Translation submission coverage and configured language checks."""
import re
from collections import Counter
from emt.consistency.inputs import source_signature
from emt.knowledge import view as knowledge_view


def check_rows(store, rows, items, residual=None, ignore_binding=False, notes=True, require_source=False):
    """(problems, signals) for a whole block's translation ``items`` [{id, target, source_signature, input_signature, note?}].

    Problems block a submission: coverage, input signatures, binding wording and leftover source script.
    Signals only flag: a glossary term in the source whose fixed target is absent.
    """
    problems, signals = [], []
    rows = {r["id"]: r for r in rows}
    seen_ids = [i.get("id") for i in items if isinstance(i, dict)]
    counts = Counter(seen_ids)
    for rid in sorted(r for r, count in counts.items() if count > 1):
        problems.append(f"{rid}: 重复")
    for rid in [r for r in seen_ids if r not in rows]:
        problems.append(f"{rid}: 不是本块的可译消息")
    for rid in [r for r in rows if r not in counts]:
        problems.append(f"{rid}: 缺少译文")
    terms = knowledge_view.View(store).terms()
    bound = {}  # row -> binding rules it is a member of
    if not ignore_binding:
        for item in knowledge_view.live(store, "rule").values():
            d = item["data"]
            if d.get("status") == "adopted" and (d.get("target") or {}).get("status") == "binding":
                for m in d.get("members", []):
                    bound.setdefault(m.get("id"), []).append(d)
    pattern = re.compile(residual) if residual else None
    allowed = {"id", "target", "source_signature", "input_signature", "dependencies"} | ({"note"} if notes else set())
    for i in items:
        if not isinstance(i, dict) or i.get("id") not in rows:
            continue
        rid, target = i["id"], i.get("target")
        if require_source and not isinstance(i.get("input_signature"),str):
            problems.append(f"{rid}: 必须回传 packet 中的 input_signature")
        if require_source and not isinstance(i.get("source_signature"),str):
            problems.append(f"{rid}: 必须回传 packet 中的 source_signature")
        current_source = source_signature(store, rid)
        if i.get("source_signature", current_source) != current_source:
            problems.append(f"{rid}: 原文增量已变化，请重新读取 packet 后核对译稿")
        extra = set(i) - allowed
        if extra:
            problems.append(f"{rid}: 多余字段 {', '.join(sorted(extra))}")
        if not isinstance(target, str):
            problems.append(f"{rid}: target 必须是字符串")
            continue
        if "note" in i and not isinstance(i["note"], str):
            problems.append(f"{rid}: note 必须是字符串")
        if pattern and pattern.search(target):
            problems.append(f"{rid}: 译文残留 {pattern.pattern} 字符")
        source = rows[rid]["text"]
        for rule in bound.get(rid, []):
            if rule["target"]["text"] not in target:
                problems.append(f"{rid}: 没有使用规则 {rule['id']} 的定文“{rule['target']['text']}”")
        for term in terms.values():
            if term["source"] in source and term["target"] not in target and not any(
                    a in target for a in term.get("aliases", [])):
                signals.append({"row": rid, "reason": f"原文含“{term['source']}”，译文未见“{term['target']}”"})
    return problems, signals
