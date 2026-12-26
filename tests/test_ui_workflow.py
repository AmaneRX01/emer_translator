import json

import pytest

from emt.database import Store
from conftest import review_before_translation, launch_process
from test_adapt import normalize, rewrite
from test_final import final, final_plan, send  # noqa: F401  (fixtures)
from test_rewrite import normalize_output, packet_signature, rewrite as compose_plan  # noqa: F401  (fixture)
from test_translate import work
from test_ui_server import call

@pytest.fixture
def server(api_url):
    return api_url + "p/demo/w/"


def test_decide_through_ui(server, final_plan):
    status = call(server + "decide/review")[1]
    assert status["configured"] and [b["block"] for b in status["blocks"]] == ["b1", "b2"]
    block = call(server + "decide/review?block=b1")[1]
    assert [v["track"] for v in block["rows"][0]["candidates"]] == ["channel:pa", "channel:pb"]
    code, reply, _ = call(server + "decide/review/set", {"row": "1:0", "use": "channel:nope"})
    assert code == 400 and "没有 1:0" in reply["error"]
    assert call(server + "decide/review/set", {"row": "1:0", "use": "channel:pb", "note": "取 pb"})[0] == 200
    assert call(server + "decide/review?block=b1")[1]["rows"][0]["decision"]["note"] == "取 pb"
    # Without audits every undecided row is open; a decided row is not.
    assert [r["open"] for r in call(server + "decide/review?block=b1")[1]["rows"]] == [False, True]
    assert [b["open"] for b in call(server + "decide/review")[1]["blocks"]] == [1, 1]
    # The next open row in plan order, after the given row and wrapping round.
    nxt = lambda query="": (r := call(server + "decide/review/next" + query)[1]) and (r["block"], r["row"])
    assert nxt() == nxt("?block=b1") == nxt("?block=b1&row=1:0") == ("b1", "1:1")
    assert nxt("?block=b1&row=1:1") == ("b2", "2:0")
    assert nxt("?block=b2&row=2:0") == ("b1", "1:1")
    assert call(server + "decide/review/confirm", {"block": "b1"})[0] == 200
    assert nxt("?block=b1&row=1:1") == nxt("?block=b2&row=2:0") == ("b2", "2:0")
    assert call(server + "decide/review/confirm", {"block": "b2"})[0] == 200
    assert nxt() == (None, None)
    assert call(server+"product/status")[1]["ready"]==3
    assert call(server+"end/set",{"row":"2:0","text":"三座桥了"})[0]==200
    rows=call(server+"product?block=b2")[1]["rows"]
    assert rows[0]["text"]=="三座桥了" and rows[0]["consistent"]
    assert call(server+"editions")[0]==404
    assert call(server+"end/save",{})[0]==404


def test_views(server, final_plan):
    overview = call(server + "overview")[1]
    assert [s["name"] for s in overview["stages"]][-3:] == ["translate", "compose", "review"]
    assert call(server + "loop/translate")[1]["configured"]
    assert call(server + "shared?prefix=synopsis")[1]["items"][0]["key"] == "synopsis:b1"
    assert call(server + "adapt")[1] == {"configured": False, "originals": [
        {"id": "b1", "title": None, "row_count": 2}, {"id": "b2", "title": "二", "row_count": 1}]}


def test_translation_admission_waits_for_independent_entries_before_plan(server, project, tmp_path):
    from conftest import edit_source
    from emt.consistency.inputs import input_signature

    db = project.layout.db("demo")
    with Store(db) as store:
        b1, b2 = store.block("b1"), store.block("b2")
        b1_signature = input_signature(store, "block", "b1")
    b2["visible"] = []
    edit_source(db, [{"kind": "block", "op": "replace", "id": "b2", "data": b2}])
    url = server + "loop/translate?progress=1"
    view = call(url)[1]
    assert not view["configured"]
    assert view["admission_problems"] == ["原作 · 未标路线有 2 个块的前置视野为空，独立入口待确认（b1、b2）"]

    code, error, _ = call(server + "loop/add-blocks", {"block": ["b1"]})
    assert code == 400 and view["admission_problems"][0] in error["error"]
    plan = tmp_path / "translate.json"
    plan.write_text(json.dumps({"tasks": "all"}), encoding="utf-8")
    code, _, error = project("loop", "init", "demo", "--plan", plan)
    assert code == 2 and view["admission_problems"][0] in error
    assert call(url)[1] == view

    edit_source(db, [{"kind": "block", "op": "replace", "id": "b1", "data": {**b1, "entry": True}}])
    assert call(url)[1]["admission_problems"] == ["原作 · 未标路线有 1 个块的前置视野为空，独立入口待确认（b2）"]
    edit_source(db, [{"kind": "block", "op": "replace", "id": "b2", "data": {**b2, "entry": True}}])
    with Store(db) as store:
        assert input_signature(store, "block", "b1") == b1_signature
    assert "binding-plan" in call(url)[1]["admission_problems"][0]
    review_before_translation(project)
    assert "admission_problems" not in call(url)[1]
    assert call(server + "loop/add-blocks", {"block": ["b1", "b2"]})[0] == 200
    assert call(url)[1]["configured"]


def test_rewrite_text_view(server, compose_plan, monkeypatch):
    w, n = compose_plan["w"], compose_plan["n"]
    url = server + "rewrite/compose"
    task = {"id": "a.b1", "channel": "a", "block": "b1"}
    detail = url + "?channel=a&block=b1"
    assert call(url + "?catalog=1")[1]["tasks"] == [task]
    assert call(url + "?channel=a")[0] == 400
    assert call(url + "?channel=a&block=b2")[0] == 404
    assert call(url + "?channel=other&block=b1")[0] == 404
    assert call(detail)[1] == {**task, "state": "pending", "draft": None, "rows": []}

    code, packet, err = launch_process(w, "packet", "a.b1")
    assert code == 0, err
    signature = packet_signature(packet)
    prose = "　列车来了。\n\n他走过桥。"
    (w / "draft.txt").write_text(prose, encoding="utf-8")
    assert launch_process(w, "submit", "a.b1", "draft.txt", "--expected-inputs", signature)[0] == 0
    assert call(detail)[1] == {**task, "state": "draft", "draft": prose, "rows": []}

    code, packet, err = launch_process(n, "packet", "a.b1")
    assert code == 0, err
    targets = {"1:0": "他走过桥。", "1:1": "列车来了。\n夜里起了雾。"}
    rows = [{"id": rid, "target": target} for rid, target in targets.items()]
    output = normalize_output(packet)
    (n / output).write_text(json.dumps({"rows": rows}), encoding="utf-8")
    assert launch_process(n, "submit", "a.b1", output)[0] == 0
    snapshot = {**task, "state": "normalized", "draft": prose, "rows": [
        {"id": "1:0", "speaker": "ミナ", "body": targets["1:0"]},
        {"id": "1:1", "speaker": "无名牌", "body": targets["1:1"]},
    ]}
    from emt.database import dependencies

    def reject_audit(*args, **kwargs):
        raise AssertionError("reading rewrite progress should not audit dependencies")

    with monkeypatch.context() as patch:
        patch.setattr(dependencies, "stale", reject_audit)
        assert call(url)[1]["tasks"] == [{**task, "state": "normalized"}]
        assert call(detail)[1] == snapshot

    (w / "draft.txt").write_text("后来，他走过桥。", encoding="utf-8")
    assert launch_process(w, "submit", "a.b1", "draft.txt", "--expected-inputs", signature)[0] == 0
    assert call(detail)[1] == {**snapshot, "state": "stale", "draft": "后来，他走过桥。"}


def test_workbenches_report_upstream_blockers_before_rewrite_submission(server, compose_plan):
    from conftest import edit_source
    w = compose_plan["w"]
    progress = server + "loop/translate?progress=1"
    rewrite = server + "rewrite/compose"
    detail = rewrite + "?channel=a&block=b1&verify=1"
    assert call(detail)[1]["upstream"] == {"missing": [], "stale": {}}
    code, packet, err = launch_process(w, "packet", "a.b1")
    assert code == 0, err
    assert call(progress + "&verify=1")[1]["handoff_problems"] == []

    row = {"id": "1:1", "type": "text", "speaker_id": "003", "text": "黒い列車が来た", "translatable": True}
    edit_source(compose_plan["project"].db(), [{"op": "replace", "id": "1:1", "data": row}])
    assert call(progress)[1]["tasks"][0]["states"] == {"p1": "submitted"}
    audited = call(progress + "&verify=1")[1]
    assert audited["submitted"] == {"p1": 1} and audited["current"] == {"p1": "b1"}
    assert audited["tasks"][0]["states"] == {"p1": "stale"}
    assert audited["tasks"][0]["stale"] == {"p1": 2}
    assert audited["handoff_problems"] == ["p1 · b1 待复核：1:0、1:1"]
    blocked = {"missing": [], "stale": {"p1": ["1:0", "1:1"]}}
    assert call(rewrite + "?verify=1")[1]["tasks"][0]["upstream"] == blocked
    result = call(detail)[1]
    assert result["upstream"] == blocked and result["state"] == "pending" and result["draft"] is None

    code, _, err = launch_process(w, "packet", "a.b1")
    assert code == 2 and "p1 待复核：1:0、1:1" in err
    (w / "draft.txt").write_text("他走过桥。", encoding="utf-8")
    code, _, err = launch_process(w, "submit", "a.b1", "draft.txt", "--expected-inputs", packet_signature(packet))
    assert code == 2 and "p1 待复核：1:0、1:1" in err

    comparison = server.removesuffix("w/") + "block/b1?translations=submitted"
    expected = call(comparison)[1]["retranslation"]["p1"]
    assert call(server + "loop/retranslate", {"block": "b1", "channel": "p1", "expected": expected})[0] == 200
    assert call(detail)[1]["upstream"] == {"missing": ["1:0", "1:1"], "stale": {}}
    assert call(progress + "&verify=1")[1]["handoff_problems"] == ["p1 · b1 缺少初翻：1:0、1:1"]

    from test_translate import put, submit, rows
    channel = w.parents[1] / "stage-5-translate" / "harness-p1"
    assert submit(channel, rows("b1", {"1:0": "他走过桥。", "1:1": "黑色列车。"}))[0] == 0
    assert call(progress + "&verify=1")[1]["handoff_problems"] == []
    assert launch_process(w, "packet", "a.b1")[0] == 0

    u = w.parents[1] / "stage-4-unification" / "harness-u"
    put(u, "rule:train", {"id": "train", "type": "exact_repetition", "status": "adopted",
                          "scope": "列車", "note": "沿用定文", "refs": ["1:1"], "sources": [],
                          "members": [{"id": "1:1", "quote": "列車"}, {"id": "2:0", "quote": "橋"}],
                          "visibility": {"spoiler_free": True}, "target": {"status": "binding", "text": "火车"}})
    assert call(progress + "&verify=1")[1]["handoff_problems"] == ["p1 · b1 待复核：1:1"]
    assert launch_process(w, "packet", "a.b1")[0] == 2
    assert submit(channel, rows("b1", {"1:0": "他走过桥。", "1:1": "黑色火车。"}))[0] == 0
    assert call(progress + "&verify=1")[1]["handoff_problems"] == []
    assert launch_process(w, "packet", "a.b1")[0] == 0


def test_handoff_shares_results_and_invalidates_on_file_or_database_changes(server, compose_plan, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event
    import workflow
    from emt.consistency import status

    url = server + "loop/translate?progress=1&verify=1"
    project = compose_plan["project"]
    reads = []
    reader = workflow.loop_view
    def count_reads(*args):
        reads.append(1)
        return reader(*args)
    monkeypatch.setattr(workflow, "loop_view", count_reads)
    token = status.handoff_token
    paired = Event()
    clients = Barrier(2, action=paired.set, timeout=5)
    def concurrent_token(store):
        version = token(store)
        if not paired.is_set():
            clients.wait()
        return version
    with monkeypatch.context() as patch, ThreadPoolExecutor(2) as executor:
        patch.setattr(status, "handoff_token", concurrent_token)
        first, second = list(executor.map(call, [url, url]))
    assert first[0] == second[0] == 200 and first[1] == second[1]
    assert not first[1]["handoff_problems"]
    assert call(url)[1] == first[1] and len(reads) == 1

    config = project.layout.project("demo") / "config" / "loop" / "translate.json"
    data = json.loads(config.read_bytes())
    data["tasks"][0]["label"] = "新任务名"
    config.write_text(json.dumps(data), encoding="utf-8")
    code, renamed, headers = call(url, headers={"If-None-Match": first[2]["ETag"]})
    assert code == 200 and renamed["tasks"][0]["label"] == "新任务名" and len(reads) == 2
    assert project("board", "add", "demo", "--block", "b1", "--title", "待定", "--body", "待处理")[0] == 0
    code, changed, _ = call(url, headers={"If-None-Match": headers["ETag"]})
    assert code == 200 and changed["handoff_problems"] and len(reads) == 3


def test_partial_decisions_and_plan_extension(server, final_plan, tmp_path):
    project = final_plan
    plan = tmp_path / "first-final.json"
    plan.write_text(json.dumps({"blocks": ["b1"], "core": "channel:pa", "alternatives": ["channel:pb"]}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    assert call(server + "decide/review")[1]["stage"] == "review"
    assert call(server + "loop/translate")[1]["stage"] == "translate"
    scope = {"block": "b1", "row": ["1:0"]}
    preview = call(server + "decide/review/inspect", scope)[1]
    assert preview["ready"] and preview["selected"] == 1
    assert call(server + "decide/review/confirm", {**scope, "row": []})[0] == 400
    assert call(server + "decide/review/confirm", {**scope, "row": ["1:0", "2:0"]})[0] == 400
    assert call(server + "decide/review/confirm", {**scope, "expected": "obsolete"})[0] == 409
    assert call(server + "product/status")[1]["ready"] == 0
    body = {**scope, "expected": preview["token"]}
    assert call(server + "decide/review/confirm", body)[1]["newly_decided"] == 1
    assert call(server + "decide/review/confirm", body)[1]["newly_decided"] == 0
    assert project("review", "check", "demo", "--block", "b1", "--row", "1:0")[0] == 0
    assert project("review", "check", "demo", "--block", "b1")[0] == 1
    assert project("end", "export", "demo", "--out", tmp_path / "out.json")[0] != 0
    assert call(server + "product/status")[1]["ready"] == 1
    assert call(server + "decide/review/add-blocks", {"block": ["b2"]})[1]["added"] == ["b2"]
    assert call(server + "decide/review/add-blocks", {"block": ["b2"]})[1]["added"] == []
    assert call(server + "decide/review?catalog=1")[1]["blocks"] == [{"block":"b1","rows":2}, {"block":"b2","rows":1}]
    batch = {"block": ["b1", "b2"]}
    settings = {"blocks": ["b1", "b2"], "core": "channel:pa", "alternatives": ["channel:pb"]}
    plan.write_text(json.dumps({**settings, "overrides": {"b2": "channel:missing"}}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    blocked = call(server + "decide/review/inspect", batch)[1]
    assert not blocked["ready"] and any("2:0" in issue for issue in blocked["problems"])
    assert call(server + "decide/review/confirm", batch)[0] == 400
    assert call(server + "product/status")[1]["ready"] == 1
    plan.write_text(json.dumps(settings), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    preview = call(server + "decide/review/inspect", batch)[1]
    assert preview["selected"] == 3 and preview["already_decided"] == 1
    assert call(server + "decide/review/confirm", {**batch, "expected": preview["token"]})[1]["newly_decided"] == 2
    assert project("review", "check", "demo", "--block", "b1", "--block", "b2")[0] == 0
    assert call(server + "product/status")[1]["ready"] == 3

    # Start with one block, extend the same plan, and retain its channels and decisions.
    plan = tmp_path / "first.json"
    plan.write_text(json.dumps({"tasks": [{"id": "first", "block": "b1"}]}), encoding="utf-8")
    assert project("loop", "init", "demo", "--plan", plan)[0] == 0
    add = {"block": ["b2"]}
    assert call(server + "loop/add-blocks", add)[1]["added"] == ["b2"]
    assert call(server + "loop/add-blocks", add)[1]["added"] == []
    view = call(server + "loop/translate")[1]
    assert set(view["channels"]) == {"pa", "pb"} and len(view["tasks"]) == 2
    assert call(server + "product/status")[1]["ready"] == 3


def test_live_channel_progress_and_removing_translation_tasks(server, final_plan, monkeypatch):
    from conftest import edit_source
    from emt.workflows.loop import Loop

    progress = server + "loop/translate?progress=1"
    changes = server.removesuffix("w/") + "changes?wait=0"
    before = call(changes)[1]

    def unexpected_convergence(*args):
        raise AssertionError("Live channel progress must not check board convergence")

    monkeypatch.setattr(Loop, "convergence", unexpected_convergence)
    code, view, headers = call(progress)
    assert code == 200 and view["current"] == {"pa": None, "pb": None}
    assert view["tasks"][0]["states"] == {"pa": "submitted", "pb": "submitted"}
    assert call(progress, headers={"If-None-Match": headers["ETag"]})[0] == 304
    row = {"id": "1:0", "type": "text", "speaker_id": "001", "text": "橋を越える", "translatable": True}
    edit_source(final_plan.db(), [{"op": "replace", "id": "1:0", "data": row}])
    assert call(changes)[1]["seq"] > before["seq"]
    code, view, headers = call(progress, headers={"If-None-Match": headers["ETag"]})
    assert code == 200 and view["current"] == {"pa": None, "pb": None}
    assert view["tasks"][0]["states"] == {"pa": "submitted", "pb": "submitted"}
    before = call(changes)[1]

    remove = server + "loop/remove-blocks"
    assert call(remove, {"block": []})[0] == 400
    assert call(remove, {"block": ["b1"]})[1] == {"removed": ["b1"], "total": 1}
    assert call(remove, {"block": ["b1"]})[1] == {"removed": [], "total": 1}
    assert call(changes)[1]["files"] != before["files"]
    code, view, _ = call(progress, headers={"If-None-Match": headers["ETag"]})
    assert code == 200 and [t["block"] for t in view["tasks"]] == ["b2"]
    remaining = view["tasks"][0]["states"]
    assert call(server + "decide/review?catalog=1")[1]["blocks"][0]["block"] == "b1"
    assert call(remove, {"block": ["b2"]})[1] == {"removed": ["b2"], "total": 0}
    assert call(progress)[1]["tasks"] == []
    assert call(server + "loop/add-blocks", {"block": ["b2"]})[1] == {"added": ["b2"], "total": 1}
    assert call(progress)[1]["tasks"][0]["states"] == remaining == {"pa": "submitted", "pb": "submitted"}
    assert final_plan("loop", "remove-blocks", "demo", "--block", "b2")[0] == 0


def test_progress_never_opens_consistency_index(server, final_plan, monkeypatch):
    from emt.consistency import status
    from emt.database import dependencies

    def unexpected_check(*args, **kwargs):
        raise AssertionError("Submission counts never read or compute consistency verdicts")

    monkeypatch.setattr(status, "_open", unexpected_check)
    monkeypatch.setattr(dependencies, "stale", unexpected_check)
    code, result, _ = call(server + "loop/translate?progress=1")
    assert code == 200 and result["submitted"] == {"pa": 2, "pb": 2}
    assert result["current"] == {"pa": None, "pb": None}
    assert all(t["states"] == {"pa": "submitted", "pb": "submitted"} for t in result["tasks"])
    assert "checking" not in result


def test_removing_review_blocks_preserves_marks_and_decisions(server, final):
    assert send(final["semantic"], {"block": "b2", "rows": [{"id": "2:0", "color": "green", "reason": "成立"}]})[0] == 0
    assert call(server + "decide/review/set", {"row": "2:0", "use": "channel:pb"})[0] == 200
    block = server + "decide/review?block=b2"
    original = call(block)[1]
    assert original["rows"][0]["marks"] and original["rows"][0]["decision"]
    assert call(server + "decide/review/remove-blocks", {"block": ["b2"]})[1] == {"removed": ["b2"], "total": 1}
    assert call(block)[0] == 404
    assert call(server + "product?block=b2")[1]["rows"][0]["text"] == "三座桥梁"
    assert call(server + "loop/translate?catalog=1")[1]["tasks"][1]["block"] == "b2"
    assert call(server + "decide/review/remove-blocks", {"block": ["b1"]})[1] == {"removed": ["b1"], "total": 0}
    assert call(server + "decide/review?catalog=1")[1]["blocks"] == []
    assert call(server + "decide/review/add-blocks", {"block": ["b2"]})[1] == {"added": ["b2"], "total": 1}
    assert call(block)[1] == original
    assert final["project"]("review", "remove-blocks", "demo", "--block", "b2")[0] == 0


def test_guides_through_ui(server, project):
    view = call(server + "guides")[1]
    assert "review.structure" in view["scopes"] and {b["id"] for b in view["blocks"]} == {"b1", "b2"}
    body = {"file": "review/structure", "title": "结构", "stage": ["review.structure"], "text": "逐行对应。"}
    assert call(server + "guide/set", body)[0] == 200
    assert call(server + "guide/set", {**body, "file": "../x"})[0] == 400
    assert call(server + "guide/set", {**body, "stage": ["pilot"]})[0] == 400
    preview = call(server + "guide/preview?scope=review.structure&block=b1")[1]
    assert [i["body"].strip() for i in preview["briefing"]] == ["逐行对应。"]
    view = call(server + "guides")[1]
    assert view["matrix"] == {"review.structure": {"*": ["review/structure"]}}
    assert [(g["title"], g["titled"]) for g in view["guides"]] == [("结构", True)] and view["returned"] == []
    loose = project.root / "projects" / "demo" / "guides" / "loose.md"
    loose.write_text("# 未登记\n", encoding="utf-8")
    assert call(server + "guides")[1]["unlisted"] == [{"file": "loose", "body": "# 未登记\n"}]
    assert call(server + "guide/remove", {"file": "review/structure"})[0] == 200
    assert call(server + "guides")[1]["guides"] == []


def test_translation_comparison_reads_submitted_texts_before_finalization(server, final_plan, monkeypatch):
    from emt.database import translations

    # The block has two real channel submissions and no final decision.
    url = server.removesuffix("w/") + "block/b1?translations=submitted&limit=1"
    def unnecessary_audit(*args):
        raise AssertionError("Reading submitted texts should not compute editing inputs")
    monkeypatch.setattr(translations, "get", unnecessary_audit)
    for offset, (row_id, texts) in enumerate([
        ("1:0", ["过桥", "走过桥"]), ("1:1", ["黑色列车\n第二行", "黑色的列车\n第二行"])
    ]):
        code, result, _ = call(f"{url}&offset={offset}")
        assert code == 200
        row, = result["rows"]
        assert row["id"] == row_id
        candidates = row["translation"]["candidates"]
        assert {c["track"]: c["body"] for c in candidates} == dict(zip(("channel:pa", "channel:pb"), texts))


def test_withdraw_completed_translation_and_redispatch(server, final_plan):
    channel = final_plan.root / "harnesses" / "demo" / "stage-5-translate" / "harness-pa"
    comparison = server.removesuffix("w/") + "block/b1?translations=submitted"
    withdraw = server + "loop/retranslate"
    original = call(comparison)[1]
    original_texts = [{text["track"]: text for text in row["translation"]["candidates"]} for row in original["rows"]]
    texts = [{"id": row["id"], "target": candidates["channel:pa"]["body"]}
             for row, candidates in zip(original["rows"], original_texts)]
    old_file = work(channel, "dispatch", "b1")[1]["reply_file"]
    (channel / old_file).write_text(json.dumps({"rows": texts}), encoding="utf-8")
    body = {"block": "b1", "channel": "pa", "expected": original["retranslation"]["pa"]}
    from emt.database import translations as tr
    from emt.errors import Conflict
    assert call(server + "decide/review/set", {"row": "1:1", "use": "channel:pa"})[0] == 200
    with Store(final_plan.db(), readonly=True) as s:
        assert tr.get(s, "1:1")["phase"] == "final"

    assert call(withdraw, {**body, "expected": "obsolete"})[0] == 409
    assert call(withdraw, body)[1] == {"block": "b1", "channel": "pa", "withdrawn": 2}
    assert call(withdraw, body)[0] == 409
    pending = call(comparison)[1]
    assert pending["retranslation"] == {"pb": original["retranslation"]["pb"]}
    assert [r["translation"]["candidates"] for r in pending["rows"]] == [[t["channel:pb"]] for t in original_texts]
    with Store(final_plan.db()) as s:
        phase = tr.get(s, "1:0")
        assert phase["phase"] == "pending" and tr.history(s, "1:0")[0]["body"] == texts[0]["target"]
        previous_final = tr.get(s, "1:1")
        assert not previous_final["phases"]["final"]["consistent"] and any(r["phase"] == "final" for r in tr.history(s, "1:1"))
        retired = original_texts[0]["channel:pa"]["id"]
        with pytest.raises(Conflict):
            tr.submit(s, "1:0", "initial", phase["token"], expected_inputs=phase["inputs"]["initial"], use=retired)
    view = call(server + "loop/translate?progress=1")[1]
    assert view["current"] == {"pa": "b1", "pb": None}
    assert [t["states"] for t in view["tasks"]] == [{"pa": "pending", "pb": "submitted"}, {"pa": "submitted", "pb": "submitted"}]
    assert launch_process(channel, "submit", old_file)[0] == 2

    new_task = work(channel, "dispatch")[1]
    assert "[本通道]" not in new_task["packet"]
    (channel / new_task["reply_file"]).write_text(json.dumps({"rows": texts}), encoding="utf-8")
    assert launch_process(channel, "submit", new_task["reply_file"])[0] == 0
    assert launch_process(channel, "submit", old_file)[0] == 2
    updated = call(comparison)[1]
    assert updated["retranslation"]["pa"] != body["expected"]
    assert {t["track"] for t in updated["rows"][0]["translation"]["candidates"]} == {"channel:pa", "channel:pb"}
    with Store(final_plan.db(), readonly=True) as s:
        assert tr.get(s, "1:0")["phase"] == "initial"
    assert call(server + "loop/translate?progress=1")[1]["current"] == {"pa": None, "pb": None}


def test_edit_block_and_tag_guide_memberships(server, project, tmp_path):
    spec = tmp_path / "spec.json"
    for tag, definition in (("voice", {"kind": "character", "speakers": ["001"]}), ("verse", {"kind": "register"})):
        spec.write_text(json.dumps(definition), encoding="utf-8")
        assert project("tags", "define", "demo", tag, "--input", spec)[0] == 0
    guide = {"file": "voice/poem", "stage": ["translate"], "text": "# 诗行", "reveal_after": "b1"}
    assert call(server + "guide/set", guide)[0] == 200

    def edit(group, key, value, add=(), remove=()):
        return call(server + "tags/edit-" + group, {key: value, "add": list(add), "remove": list(remove)})[:2]

    def preview(bid):
        return call(server + "guide/preview?scope=translate&block=" + bid)[1]

    before = call(server + "guides")[2]["ETag"]
    assert edit("guides", "tag", "voice", add=["voice/poem"])[0] == 200
    assert call(server + "guides", headers={"If-None-Match": before})[0] == 200
    assert preview("b1")["briefing"][0]["via"] == ["voice"] and not preview("b2")["briefing"]
    assert edit("block", "block", "b1", add=["verse"], remove=["voice"]) == (200, {"block": "b1", "tags": ["verse"]})
    assert not preview("b1")["briefing"]
    assert edit("guides", "tag", "verse", add=["voice/poem"])[0] == 200
    assert preview("b1")["briefing"][0]["via"] == ["verse"]
    assert edit("guides", "tag", "verse", remove=["voice/poem", "missing"])[0] == 400
    assert preview("b1")["briefing"][0]["via"] == ["verse"]
    assert edit("guides", "tag", "verse", remove=["voice/poem"])[0] == 200
    assert edit("block", "block", "b1", add=["voice"], remove=["verse"])[0] == 200
    assert preview("b1")["briefing"][0]["via"] == ["voice"]
    assert edit("guides", "tag", "voice", remove=["voice/poem"])[0] == 200
    assert not preview("b1")["briefing"]
    view = call(server + "guides")[1]
    saved = view["guides"][0]
    assert (saved["tags"], saved["stages"], saved["reveal_after"], saved["body"].strip()) == ([], ["translate"], "b1", "# 诗行")
    b1 = next(b for b in view["blocks"] if b["id"] == "b1")
    assert b1["tags"] == ["voice"] and not b1["stored"]  # restored automatic matching
    assert call(server + "guide/set", {**guide, "tag": []})[0] == 200 and not preview("b1")["briefing"]
    assert call(server + "guide/set", guide)[0] == 200 and preview("b1")["briefing"][0]["via"] == "*"


def test_adapt_through_ui(server, adapt):
    w, n, project = adapt["w"], adapt["n"], adapt["project"]
    catalog = call(server + "adapt?catalog=1")[1]
    assert catalog["configured"] and [e["id"] for e in catalog["editions"]] == ["kids"]
    assert [(t["id"], t["blocks"], t["outputs"]) for t in catalog["tasks"]] == [("kids.b1", ["b1"], []), ("kids.b2", ["b2"], [])]
    assert "state" not in catalog["tasks"][0] and catalog["orphans"] == [] and "complete" not in catalog
    view = call(server + "adapt")[1]
    assert [t["state"] for t in view["tasks"]] == ["pending", "pending"] and not view["complete"]

    rewrite(w, "kids.b1", "ミナは橋を渡った。")
    assert call(server + "adapt")[1]["tasks"][0]["state"] == "draft"
    assert normalize(n, "kids.b1", [{"rows": [{"type": "text", "speaker_id": None, "text": t} for t in ("一", "二")]}])[0] == 0
    view = call(server + "adapt")[1]
    assert [(t["state"], t["outputs"]) for t in view["tasks"]] == [("normalized", ["b1.kids"]), ("pending", [])]
    assert view["pending"] == ["kids.b2: pending"]
    edition = next(b for b in call(server[:-2] + "blocks")[1]["blocks"] if b["id"] == "b1.kids")
    assert edition["edition"] == "kids"  # what the translate/review block pickers mark with a chip

    # The overview counts the original work and each edition apart.
    overview = call(server + "overview")[1]
    assert overview["editions"] == [{"edition": None, "total": 3, "ready": 0, "inconsistent": 0},
                                    {"edition": "kids", "total": 2, "ready": 0, "inconsistent": 0}]

    # Dropping b1 from the plan leaves its edition block behind until it is pruned.
    adapt["plan"].write_text(json.dumps({"editions": [{"id": "kids", "rewrite": "w", "normalize": "n"}],
                                         "tasks": [{"id": "kids.b2", "edition": "kids", "blocks": ["b2"]}]}), encoding="utf-8")
    assert project("adapt", "init", "demo", "--plan", adapt["plan"])[0] == 0
    view = call(server + "adapt")[1]
    assert view["orphans"] == [{"id": "b1.kids", "edition": "kids", "title": None, "derived_from": ["b1"]}]
    assert not view["complete"] and any("b1.kids" in p for p in view["pending"])
    assert call(server + "adapt/prune", {})[1] == {"excluded": ["b1.kids"]}
    assert call(server + "adapt?catalog=1")[1]["orphans"] == []

    assert call(server + "adapt/add-blocks", {"block": "b1"})[0] == 400  # a list of block ids
    assert call(server + "adapt/add-blocks", {"block": ["b1"], "edition": ["nope"]})[0] == 400
    assert call(server + "adapt/add-blocks", {"block": ["b2.kids"]})[0] == 400  # only original blocks
    assert call(server + "adapt/add-blocks", {"block": ["b1"], "edition": ["kids"]})[1]["added"] == 1
    assert [t["id"] for t in call(server + "adapt?catalog=1")[1]["tasks"]] == ["kids.b2", "kids.b1"]


@pytest.mark.parametrize("path, body", [
    ("tags/edit-block", {"block": ["b1"], "add": [], "remove": []}),
    ("tags/edit-block", {"block": "b1", "add": "verse", "remove": []}),
    ("loop/add-blocks", {"block": "b1"}),
    ("loop/add-blocks", {"block": [1]}),
    ("board/decide", {"id": 1, "rev": 0, "decision": "bogus"}),
    ("board/decide", {"id": 1, "rev": 0}),
    ("board/edit", {"id": "1", "rev": 0, "status": "resolved"}),
    ("board/edit", {"id": 1, "rev": 0, "blocking": 1}),
    ("guide/set", {"file": "a", "stage": "translate"}),
    ("decide/review/set", {"row": 1, "text": "x"}),
    ("decide/review/confirm", {"block": {"b1": 1}}),
    ("unify/answer", {"question": "q", "unresolved": "yes"}),
    ("loop/add-blocks", {}),  # required: a kind without null and without a default
    ("decide/review/set", {"text": "x"}),
])
def test_wrong_body_types_are_400(server, path, body):
    code, reply, _ = call(server + path, body)
    assert code == 400 and "字段" in reply["error"], reply


def test_unreadable_guide_does_not_break_the_guides_page(server, project):
    body = {"file": "review/structure", "title": "结构", "stage": ["review.structure"], "text": "逐行对应。"}
    assert call(server + "guide/set", body)[0] == 200
    assert call(server + "guide/set", {**body, "file": "ok", "stage": ["translate"]})[0] == 200
    folder = project.root / "projects" / "demo" / "guides"
    (folder / "review" / "structure.md").write_bytes("结构".encode("gbk"))
    (folder / "loose.md").write_bytes(b"\xff\xfe")
    (folder / "fine.md").write_text("# 可用\n", encoding="utf-8")
    code, view, _ = call(server + "guides")
    assert code == 200, view
    assert [u["file"] for u in view["unreadable"]] == ["loose", "review/structure"]
    assert view["unlisted"] == [{"file": "fine", "body": "# 可用\n"}]
    listed = {g["file"]: g for g in view["guides"]}
    assert listed["ok"]["body"] == "逐行对应。\n" and listed["review/structure"]["body"] is None
    assert "UTF-8" in listed["review/structure"]["unreadable"]
    assert any(p.startswith("guides/loose.md") for p in view["problems"])
    assert call(server + "guide/preview?scope=translate&block=b1")[0] == 200
    code, reply, _ = call(server + "guide/preview?scope=review.structure&block=b1")
    assert code == 400 and "guides/review/structure.md" in reply["error"]
    assert call(server + "guide/remove", {"file": "loose"})[0] == 200  # the bad file can be deleted from the page
    assert call(server + "guide/set", {**body, "text": "重写。"})[0] == 200  # or overwritten from the editor
    assert call(server + "guides")[1]["unreadable"] == []


def test_find_lines_by_text_speaker_and_final(server, final_plan):
    from urllib.parse import quote
    find = lambda query="": call(server + "find" + quote(query, safe="?&=:"))[1]
    everything = find()
    assert [r["id"] for r in everything["rows"]] == ["1:0", "1:1", "2:0"] and everything["total"] == 3
    assert {s["name"]: s["count"] for s in everything["speakers"]}["ミナ"] == 1
    assert [r["id"] for r in find("?speaker=ミナ")["rows"]] == ["1:0"]
    assert [r["id"] for r in find("?q=橋")["rows"]] == ["1:0", "2:0"]
    assert find("?q=橋&in=text")["total"] == 0 and find("?status=present")["total"] == 0
    assert call(server + "end/set", {"row": "2:0", "text": "三座桥"})[0] == 200
    # The cached index follows the write.
    hit = find("?q=桥&in=text")["rows"]
    assert [(r["id"], r["block"], r["text"]) for r in hit] == [("2:0", "b2", "三座桥")]
    assert [r["id"] for r in find("?status=missing&block=b1")["rows"]] == ["1:0", "1:1"]
    assert [r["id"] for r in find("?q=^三&regex=1")["rows"]] == ["2:0"]
    assert find("?scope=original&limit=1&offset=1")["rows"][0]["id"] == "1:1"
    assert find("?scope=edition:kids")["total"] == 0
    assert call(server + "find?q=%28&regex=1")[0] == 400 and call(server + "find?in=nope")[0] == 400


def test_stale_review_candidate_and_end_edit_via_ui_api(server, final_plan):
    project = final_plan
    with Store(project.db()) as store:
        store.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"}, actor="user")
    rows = {r["id"]: r for r in call(server + "decide/review?block=b1")[1]["rows"]}
    assert rows["1:0"]["base"]["stale"] is True and rows["1:1"]["base"]["stale"] is False
    # Without allow_stale, confirm rejects stale base candidates.
    code, reply, _ = call(server + "decide/review/confirm",
                          {"block": "b1", "row": "1:0", "expected": {"1:0": rows["1:0"]["base"]["id"]}})
    assert code == 400 and "译文依据已变" in reply["error"]
    # With allow_stale, confirming the reviewed row succeeds and marks it decided & ready.
    code, reply, _ = call(server + "decide/review/confirm",
                          {"block": "b1", "row": "1:0", "expected": {"1:0": rows["1:0"]["base"]["id"]}, "allow_stale": True})
    assert code == 200 and reply["newly_decided"] == 1
    assert call(server + "decide/review?block=b1")[1]["rows"][0]["decision"] is not None
    # Updating the term again makes 1:0's final text stale; editing directly on the End page still works.
    with Store(project.db()) as store:
        store.put_knowledge("term:橋", None, {"source": "橋", "target": "大桥"}, actor="user")
    end_row = call(server + "product?block=b1")[1]["rows"][0]
    assert end_row["consistent"] is False
    code, reply, _ = call(server + "end/set",
                          {"row": "1:0", "text": "过大桥", "expected": end_row["token"],
                           "expected_inputs": end_row["expected_inputs"]})
    assert code == 200 and reply["current"]["body"] == "过大桥" and reply["current"]["consistent"] is True
