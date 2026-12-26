"""Sentence stages with content-based consistency. No business versions."""
from __future__ import annotations
import json
import re
from emt.errors import Conflict, ToolError
from emt.consistency import inputs as consistency
from emt.database.records import CURRENT_TEXT, TEXT_WITHDRAWN
from emt.database.store import ALL, edition_clause
from emt.serialization import now, dumps, digest

PHASES = ("initial", "normalized", "final")


def language_of(store, language=None):
    from emt.documents.files import project
    language = language if language is not None else project(store).get("target_language","zh-Hans")
    return normalize_language(language)


def normalize_language(language):
    if not isinstance(language,str) or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*",language):
        raise ToolError("language 必须是语言标签")
    parts=language.split("-")
    return "-".join([parts[0].lower(),*[p.title() if len(p)==4 and p.isalpha() else p.upper() if len(p)==2 and p.isalpha() else p.lower() for p in parts[1:]]])


def _row(store,row):
    if not isinstance(row,str):
        raise ToolError("row 必须是原文行 ID")
    found=store.conn.execute("SELECT * FROM row WHERE id=?",(row,)).fetchone()
    if found is None or not found["translatable"]:
        raise ToolError(f"{row} 不是可译原文行")
    return found


STAGE_TEXT = f"SELECT v.*,t.body,t.track,({TEXT_WITHDRAWN}) AS withdrawn FROM stage_record v JOIN text t ON t.id=v.text "
HEADS = (STAGE_TEXT + "WHERE v.id IN "
         "(SELECT MAX(id) FROM stage_record WHERE language=? AND row IN ({}) GROUP BY row,phase)")


def _heads(store,row,language):
    """{phase: latest stage record} of one row; memoized per row outside write transactions."""
    def read():
        return {r["phase"]:dict(r) for r in store.conn.execute(HEADS.format("?"),(language,row))}
    return read() if store.writing else consistency.memo(store,("heads",language,row),read)


def _states(store,heads):
    from emt.database.dependencies import stale
    result={}
    for phase in PHASES:
        if phase not in heads:
            continue
        item=heads[phase]
        if phase == "initial" and item["withdrawn"]:
            continue
        same=not item["withdrawn"] and item["source_signature"] == consistency.source_signature(store,item["row"])
        same = same and not stale(store,f"stage:{item['id']}",1)
        if item["upstream_phase"]:
            upstream=result.get(item["upstream_phase"])
            same = same and bool(upstream and upstream["consistent"] and consistency.value_signature(upstream["body"]) == item["upstream_signature"])
        result[phase]={**item,"consistent":bool(same)}
        del result[phase]["withdrawn"]
    return result


@consistency.cached
def _view(store,row,language):
    """One row's phases. Memoized within an operation outside write transactions (like ``_heads``), so a
    row checked by several reads of one view is computed once; callers copy before adding keys."""
    if store.writing:
        return _build_view(store,row,language)
    return consistency.memo(store,("view",row,language),lambda:_build_view(store,row,language))


def _build_view(store,row,language):
    active=consistency.source_value(store,row) is not None
    phases=_states(store,_heads(store,row,language))
    valid=[phases[p] for p in PHASES if p in phases and phases[p]["consistent"]]
    signature=consistency.source_signature(store,row)
    token=digest(dumps({p:{"body":r["body"],"note":r["note"]} for p,r in phases.items()}),signature)
    return {"row":row,"language":language,"token":token,"source_signature":signature,"active":active,
            "phase":"excluded" if not active else valid[-1]["phase"] if valid else "pending",
            "consistent":bool(active and phases and all(v["consistent"] for v in phases.values())),
            "current":valid[-1] if valid else None,"phases":phases}


def submitted_candidates(store, rows, language=None):
    """Latest submitted text on each track for the requested rows, without computing editing or review state."""
    language = language_of(store, language)
    grouped = {row: [] for row in rows}
    ids = list(grouped)
    for start in range(0, len(ids), 500):
        page = ids[start:start + 500]
        placeholders = ",".join("?" for _ in page)
        for record in store.conn.execute(
            f"SELECT t.row,t.id,t.track,t.body,t.note,t.created_at,p.spans FROM text t "
            f"LEFT JOIN term_positions p ON p.text_id=t.id WHERE t.row IN ({placeholders}) "
            f"AND t.language=? AND {CURRENT_TEXT} ORDER BY t.id",
            (*page, language),
        ):
            candidate = dict(record)
            saved = candidate.pop("spans")
            if saved:
                candidate["substitutions"] = [[start, end] for start, end, _ in json.loads(saved)]
            grouped[candidate.pop("row")].append(candidate)
    return grouped


@consistency.cached
def get(store,row,language=None):
    _row(store,row)
    language=language_of(store,language)
    result={**_view(store,row,language)}
    result["inputs"]={p:consistency.input_signature(store,"selection",consistency.selection_key(row,language,p)) for p in PHASES}
    result["candidates"] = submitted_candidates(store, [row], language)[row]
    return result


@consistency.cached
def list_rows(store,language=None,block=None,edition=ALL):
    """Translatable sentences in play order: of ``block``, or of ``edition`` (``Store.blocks``)."""
    language=language_of(store,language)
    if block is not None and store.block(block) is None:
        raise ToolError(f"没有剧情块 {block}")
    where,params=edition_clause(edition, "b")
    scope="" if edition is ALL else f" AND {where}"
    rows=store.conn.execute("SELECT r.id FROM row r JOIN block b ON b.id=r.block WHERE r.translatable AND r.active AND b.active "
                            f"AND (? IS NULL OR r.block=?){scope} ORDER BY b.ord,r.ord",(block,block,*params)).fetchall()
    prefetch(store,[r[0] for r in rows],language)
    return [_view(store,r[0],language) for r in rows]


def prefetch(store,rows,language):
    """Read the given rows' phase heads and sources in bulk into the operation's cache."""
    cache=getattr(store,"_input_cache",None)
    if cache is not None and not store.writing:
        wanted=[r for r in dict.fromkeys(rows) if ("heads",language,r) not in cache]
        if wanted:
            cache.start(store)
        for start in range(0,len(wanted),500):
            chunk=wanted[start:start+500]
            found={r:{} for r in chunk}
            for r in store.conn.execute(HEADS.format(",".join("?"*len(chunk))),(language,*chunk)):
                found[r["row"]][r["phase"]]=dict(r)
            for r in chunk:
                cache[("heads",language,r)]=found[r]
        from emt.consistency import status
        status.prefetch(store,[(f"stage:{h['id']}",1) for r in rows for h in cache.get(("heads",language,r),{}).values()])
    consistency.prefetch_sources(store,rows)


def history(store,row,language=None):
    _row(store,row)
    return [dict(r) for r in store.conn.execute("SELECT v.id,v.phase,v.actor,v.origin,v.note,v.created_at,t.body,t.track "
        "FROM stage_record v JOIN text t ON t.id=v.text WHERE v.row=? AND v.language=? ORDER BY v.id",(row,language_of(store,language)))]


def _append(store,tid,phase,actor,origin,note="",strict=False,at=None):
    from emt.database import dependencies
    t=store.conn.execute(f"SELECT t.*,({TEXT_WITHDRAWN}) AS withdrawn FROM text t WHERE t.id=?",(tid,)).fetchone()
    if t is None or t["row"] is None or phase not in PHASES:
        raise ToolError("译文必须属于原文行，phase 必须是 initial、normalized 或 final")
    if t["withdrawn"]:
        raise Conflict("这份译文已移出当前结果，请选用最新译文")
    if not store.row_blocks([t["row"]]):
        raise Conflict("原文已经排除")
    text_stale = bool(not strict and phase == "final" and dependencies.stale(store, f"text:{tid}", 1))
    if not strict and phase=="final" and not text_stale:
        selected="initial" if t["track"].startswith("channel:") else "normalized" if t["track"].startswith("rewrite:") else None
        if selected:
            _append(store,tid,selected,actor,origin,at=at)
    heads=_states(store,_heads(store,t["row"],t["language"]))
    lower=PHASES[:PHASES.index(phase)]
    upstream=next((heads[p] for p in reversed(lower) if p in heads and heads[p]["consistent"]),None)
    if strict and lower and not (heads.get(phase) or {}).get("consistent") and (upstream is None or upstream["phase"]!=lower[-1]):
        raise ToolError(f"本句须先完成一致的 {lower[-1]} 阶段")
    upstream_phase=upstream["phase"] if upstream else None
    upstream_signature=consistency.value_signature(upstream["body"]) if upstream else None
    old=heads.get(phase)
    if old and old["consistent"] and (old["text"],old["body"],old["upstream_phase"],old["upstream_signature"],old["note"]) == (tid,t["body"],upstream_phase,upstream_signature,note):
        return old["id"]
    c=store.conn
    rid=c.execute("INSERT INTO stage_record(row,language,phase,text,upstream_phase,upstream_signature,source_signature,actor,origin,note,created_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)",(t["row"],t["language"],phase,tid,
                  upstream_phase,upstream_signature,consistency.source_signature(store,t["row"]),actor,origin,note,at or now())).lastrowid
    inputs=[{"kind":"selection","key":consistency.selection_key(t["row"],t["language"],phase)}]
    if not strict and phase in ("initial","normalized") and t["harness"]:
        inputs=[{"kind":"selection","key":consistency.selection_key(t["row"],t["language"],t["stage"],t["harness"])}]
    for r in c.execute(
            "SELECT kind,key,path,ref FROM dependency WHERE owner=? AND revision='1' AND kind NOT IN ('source','selection')",
            (f"text:{tid}",)):
        if text_stale:
            if consistency.input_signature(store, r["kind"], r["key"], r["path"]) is not None:
                inputs.append({"kind": r["kind"], "key": r["key"], "path": r["path"]})
        else:
            inputs.append({"kind": r["kind"], "key": r["key"], "path": r["path"], "signature": r["ref"]})
    dependencies.register(store,f"stage:{rid}",1,inputs)
    c.execute("DELETE FROM dependency WHERE owner IN (SELECT 'stage:' || id FROM stage_record WHERE row=? AND language=? AND phase=? AND id<?)",
              (t["row"], t["language"], phase, rid))
    return rid


def candidate(store,tid,actor,origin=None):
    t=store.conn.execute("SELECT * FROM text WHERE id=?",(tid,)).fetchone()
    phase="initial" if t["track"].startswith("channel:") else "normalized" if t["track"].startswith("rewrite:") else None
    if phase:
        head=_heads(store,t["row"],t["language"]).get(phase)
        if head is None or head["withdrawn"] or head["track"]==t["track"]:
            _append(store,tid,phase,actor,origin or ("machine" if t["harness"] else "human"),at=t["created_at"])


@consistency.cached
def submit(store,row,phase,expected,*,expected_inputs,language=None,body=None,use=None,actor="user",origin="human",note="",dependencies=None,strict=True):
    from emt.database.records import _put_text, _decide
    language=language_of(store,language)
    if phase not in PHASES or not isinstance(expected,str) or not isinstance(expected_inputs,str):
        raise ToolError("提交必须携带 phase、expected 和 expected_inputs")
    if origin not in ("human","machine") or not isinstance(actor,str) or not actor.strip() or not isinstance(note,str):
        raise ToolError("操作者、来源或说明无效")
    if (body is None)==(use is None) or (body is not None and (not isinstance(body,str) or not body.strip())):
        raise ToolError("必须提供非空 body 或一个候选 use ID")
    if use is not None and type(use) is not int:
        raise ToolError("use 必须是候选 ID")
    with store.tx(actor,"translation.submit",f"{row}/{language}",{"phase":phase}):
        _row(store,row)
        state=get(store,row,language)
        if not state["active"]:
            raise ToolError("原文行已排除")
        if expected!=state["token"] or expected_inputs!=state["inputs"][phase]:
            raise Conflict("当前句子或相关输入已变化，请重新读取后提交")
        if use is not None:
            t=store.conn.execute("SELECT * FROM text WHERE id=?",(use,)).fetchone()
            if t is None or t["row"]!=row or t["language"]!=language:
                raise ToolError("候选文字必须属于本句和目标语言")
            tid=use
        else:
            existing=state["phases"].get(phase)
            same=next((v for v in (existing,state["current"]) if v and v["consistent"] and dependencies is None and v["body"]==body),None)
            if same:
                tid=same["text"]
            else:
                tid,_=_put_text(store,f"sentence:{phase}:{origin}:{actor}",phase,None,
                    {"row":row,"body":body,"dependencies":dependencies},language)
        _append(store,tid,phase,actor,origin,note,strict=strict)
        if phase=="final":
            _decide(store,"review",[{"anchor":f"row:{row}","text":tid,"note":note}],actor,language,sync=False)
    return get(store,row,language)
