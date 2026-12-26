"""Current final outputs. Export is a derived operation, not a numbered edition."""
import json
from emt.errors import ToolError
from emt.database import translations, records
from emt.database.project_lock import locked
from emt.consistency import inputs as consistency


def _states(store, language, block, edition):
    """Sentences of the original work, or of one adapted edition; a block request covers that block."""
    if edition is not None and not store.blocks(edition):
        raise ToolError(f"没有改写版本 {edition}")
    if block is not None:
        info = store.block(block)
        if info is None:
            raise ToolError(f"没有剧情块 {block}")
        if edition is not None and info.get("edition") != edition:
            raise ToolError(f"剧情块 {block} 不属于改写版本 {edition}")
        return translations.list_rows(store, language, block)
    return translations.list_rows(store, language, edition=edition)


@consistency.cached
def by_edition(store, language=None):
    """Final-text readiness of the original work and of each adapted edition, in play order:
    ``[{"edition": None (the original work) | edition id, "total": sentences, "ready": sentences whose final
    text is consistent with its inputs (as ``summary``), "inconsistent": sentences with any stage product that
    is not}]``. Scopes without translatable sentences are left out."""
    editions = {b["id"]: b.get("edition") for b in store.blocks()}
    scopes = {}
    for s in translations.list_rows(store, language):
        edition = editions.get(consistency.source_value(store, s["row"])["block"])
        scope = scopes.setdefault(edition, {"edition": edition, "total": 0, "ready": 0, "inconsistent": 0})
        final = s["phases"].get("final")
        scope["total"] += 1
        scope["ready"] += bool(final and final["consistent"])
        scope["inconsistent"] += any(not v["consistent"] for v in s["phases"].values())
    return list(scopes.values())


@consistency.cached
def summary(store, language=None, block=None, edition=None):
    """How many sentences have a final text consistent with its inputs."""
    states=_states(store,language,block,edition)
    ready=sum(bool((final:=s["phases"].get("final")) and final["consistent"]) for s in states)
    return {"consistent":bool(states) and ready==len(states),"ready":ready,"total":len(states)}


@consistency.cached
def view(store, language=None, block=None, edition=None, *, include_inputs=True):
    states = _states(store, language, block, edition)
    rows = []
    for state in states:
        source = consistency.source_value(store, state["row"])["data"]  # read with the states
        final = state["phases"].get("final")
        entry = {"id": state["row"], "source": source["text"], "speaker": source.get("speaker_name") or source.get("speaker_id"),
                 "text": final["body"] if final else None, "consistent": bool(final and final["consistent"]),
                 "token": state["token"], "language": state["language"]}
        if include_inputs:
            entry["expected_inputs"] = consistency.input_signature(
                store, "selection", consistency.selection_key(state["row"], state["language"], "final"))
        rows.append(entry)
    return {"rows": rows, "consistent": bool(rows) and all(r["consistent"] for r in rows),
            "ready": sum(r["consistent"] for r in rows), "total": len(rows)}


def export(store, out, language=None, edition=None):
    """The final texts of the original work, or of one adapted edition (``edition``)."""
    result = view(store, language, edition=edition, include_inputs=False)
    if not result["consistent"]:
        raise ToolError("存在缺少终稿或与相关输入不一致的句子，不能导出")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([{"id": r["id"], "target": r["text"]} for r in result["rows"]], ensure_ascii=False, indent=2), encoding="utf-8")
    return {"out": str(out.resolve()), "rows": result["total"], "consistent": True}


def run(store, args):
    language = getattr(args, "language", None)
    if args.action in ("show", "check"):
        result = view(store, language, edition=getattr(args, "edition", None), include_inputs=args.action == "show")
        return (result, 0 if result["consistent"] else 1) if args.action == "check" else result
    if args.action == "export":
        return export(store, args.out, language, getattr(args, "edition", None))
    with locked(store.path):
        state = translations.get(store, args.row, language)
        use = None
        if args.use:
            selected = records.current_texts(store, args.use, [args.row], language).get(args.row)
            if not selected:
                raise ToolError("该轨道没有本句候选")
            use = selected["id"]
        return translations.submit(
            store, args.row, "final", state["token"], expected_inputs=state["inputs"]["final"],
            language=language, body=args.text if use is None else None, use=use, strict=False)
