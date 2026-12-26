import json

import pytest

from conftest import confirm_bindings, call as run
from test_translate import put, submit as submit_translation, rows as translation


@pytest.fixture
def purify(project, tmp_path):
    base = project.root / "harnesses" / "demo"
    project("harness", "create", "demo", "unification", "--id", "u")
    u = base / "stage-4-unification" / "harness-u"
    put(u, "rule:train", {"id": "train", "type": "exact_repetition", "status": "adopted", "scope": "s", "note": "n",
                          "refs": ["1:1"], "members": [{"id": "1:0", "quote": "橋"}, {"id": "1:1", "quote": "列車"}],
                          "sources": [], "visibility": {"spoiler_free": True}, "target": {"status": "binding", "text": "列车"}})
    for b, r in (("b1", "1:0"), ("b2", "2:0")):
        put(u, f"synopsis:{b}", {"summary": f"{b} 梗概", "refs": [r], "sources": []})
    project("knowledge", "check", "demo")
    confirm_bindings(u)
    plan = tmp_path / "loop.json"
    plan.write_text(json.dumps({"knowledge": "v1", "tasks": [{"id": "t1", "block": "b1"}]}), encoding="utf-8")
    project("loop", "init", "demo", "--plan", plan)
    for hid, texts in (("p1", {"1:0": "过桥的列车", "1:1": "黑色列车"}), ("p2", {"1:0": "过了桥的列车", "1:1": "黑色的列车"})):
        project("harness", "create", "demo", "translate", "--id", hid)
        project("loop", "channel", "demo", hid)
        assert submit_translation(base / "stage-5-translate" / f"harness-{hid}", translation("b1", texts))[0] == 0
    for role, hid in (("binding", "pb"), ("cross", "pc")):
        assert project("harness", "create", "demo", "review", "--role", role, "--id", hid)[0] == 0
    pplan = tmp_path / "purify.json"
    pplan.write_text(json.dumps({"knowledge": "v1", "blocks": ["b1"], "core": "channel:p1", "alternatives": ["channel:p2"]}),
                     encoding="utf-8")
    assert project("review", "init", "demo", "--plan", pplan)[0] == 0
    return {"project": project, "pb": base / "stage-7-review" / "harness-pb", "pc": base / "stage-7-review" / "harness-pc"}


def send(d, data):
    (d / "x.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return run(d, "submit", "x.json")


def test_cross_groups_alternatives_and_overlapping_context_by_position(project, tmp_path):
    from conftest import edit_source, launch, launch_process
    from emt.database import Store, records
    ids = [f"1:{i}" for i in range(8)]
    edit_source(project.db(), [{"op": "add", "id": rid, "block": "b1",
                                "data": {"id": rid, "type": "text", "speaker_id": None, "text": "原文"}}
                               for rid in ids[2:]])
    with Store(project.db()) as s:
        for h in ("base", "a", "b"):
            records.put_texts(s, f"channel:{h}", "translate", h,
                              [{"row": rid, "body": f"{h}译文{i}\n续句"} for i, rid in enumerate(ids)], "test")
    plan = tmp_path / "cross.json"
    plan.write_text(json.dumps({"blocks": ["b1"], "core": "channel:base",
                                "alternatives": ["channel:a", "channel:b"]}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    assert project("harness", "create", "demo", "review", "--role", "cross", "--id", "c")[0] == 0
    d = project.root / "harnesses" / "demo" / "stage-7-review" / "harness-c"
    code, out, err = launch_process(d, "packet", "b1")
    assert code == 0, err
    assert "16 对" in out and "仅语境" not in out and "原文" not in out
    assert out.count("现选：") == 8 and out.count("备选 channel:") == 16
    assert len(out) < 900
    assert out.count("base译文2") == 1 and "备选 channel:b：b译文2\n    续句" in out
    flags = ("--row", "1:1", "--row", "1:3", "--row", "1:7")
    code, part, err = launch(d, "packet", "b1", *flags)
    assert code == 0, err
    assert part.count("仅语境 1:2：base译文2") == 1 and "a译文2" not in part
    assert "base译文5" not in part and "……" in part and "6 对" in part
    assert part.endswith(" ".join(flags) + "\n")
    marks = [{"id": rid, "alternative": f"channel:{h}", "color": "green", "reason": "同义"}
             for rid in (ids[1], ids[3], ids[7]) for h in ("a", "b")]
    for selected, expected in ((marks[1:], 1), (marks, 0)):
        (d / "result.json").write_text(json.dumps({"block": "b1", "rows": selected}), encoding="utf-8")
        assert launch(d, "submit", "result.json", *flags)[0] == expected


def test_partial_binding_scan_does_not_block_other_rows_or_clear_marks(purify):
    pb, pc, project = purify["pb"], purify["pc"], purify["project"]
    for rid in ("1:0", "1:1"):
        scope = ("--block", "b1", "--row", rid)
        assert [r["id"] for r in run(pb, "packet", *scope)[1]["rows"]] == [rid]
        (pb / "part.json").write_text(json.dumps({"rows": [{"rule": "train", "id": rid,
            "status": "clear", "reason": "已落实"}]}), encoding="utf-8")
        assert run(pb, "submit", "part.json", *scope)[0] == 0
        pairs = run(pc, "packet", "b1", "--row", rid)[1]["pairs"]
        assert [r["id"] for r in pairs] == [rid]
        (pc / "part.json").write_text(json.dumps({"block": "b1", "rows": [
            {"id": rid, "alternative": pairs[0]["alternative"], "color": "green", "reason": "同义"}]}), encoding="utf-8")
        assert run(pc, "submit", "part.json", "--row", rid)[0] == 0
        if rid == "1:0":
            assert project("review", "inspect", "demo", "--block", "b1")[1]["ready"] is False
            assert project("review", "confirm", "demo", *scope)[0] == 0
    block = project("review", "status", "demo")[1]["blocks"][0]
    assert block["binding_pending"] == 0 and block["cross"]["green"] == 2


def test_binding_cross_and_decisions(purify):
    pb, pc, project = purify["pb"], purify["pc"], purify["project"]
    rows = run(pb, "packet")[1]["rows"]
    assert [(r["rule"], r["id"], r["core"]) for r in rows] == [("train", "1:0", "过桥的列车"), ("train", "1:1", "黑色列车")]
    code, reply = send(pb, {"rows": [{"rule": "train", "id": "1:0", "status": "clear", "reason": "含列车"}]})
    assert code == 1 and "缺少 train|1:1" in reply["problems"]
    assert send(pb, {"rows": [{"rule": "train", "id": "1:0", "status": "clear", "reason": "含列车"},
                              {"rule": "train", "id": "1:1", "status": "conflict", "reason": "备选写成“的列车”"}]})[0] == 0
    pairs = run(pc, "packet", "b1")[1]["pairs"]
    assert [(p["id"], p["alternative"]) for p in pairs] == [("1:0", "channel:p2"), ("1:1", "channel:p2")]
    assert pairs[1]["before"] == "过桥的列车"
    assert send(pc, {"block": "b1", "rows": [{"id": "1:0", "alternative": "channel:p2", "color": "green", "reason": "同义"},
                                             {"id": "1:1", "alternative": "channel:p2", "color": "yellow", "reason": "多“的”"}]})[0] == 0
    status = project("review", "status", "demo")[1]["blocks"][0]
    assert status["cross"] == {"green": 1, "yellow": 1, "red": 0} and status["binding_pending"] == 1
    code, _, err = project("review", "confirm", "demo", "--block", "b1")
    assert code == 2 and "需要用户裁决" in err
    assert project("review", "rule", "demo", "train", "--reason", "备选不影响现选")[0] == 0
    assert project("review", "set", "demo", "1:1", "--text", "黑色的火车")[0] == 2  # breaks the binding wording
    assert project("review", "set", "demo", "1:1", "--use", "channel:p2", "--note", "取备选")[0] == 0
    assert project("review", "check", "demo")[0] == 1
    assert project("review", "confirm", "demo", "--block", "b1")[1]["confirmed"] == 2
    assert project("review", "check", "demo")[0] == 0
    # The cross base is now the user's decision for 1:1: the old mark referenced the core text.
    assert run(pc, "packet", "b1")[1]["pairs"][1]["base"] == "黑色的列车"


def test_publish_target_updates_current_rule(purify):
    project = purify["project"]
    out = project("review", "target", "demo", "train", "--text", "火车")[1]
    assert out == {"rule": "train", "updated": True}
    assert next(i for i in project("knowledge", "list", "demo")[1]["items"] if i["key"] == "rule:train")["data"]["target"]["text"] == "火车"


def test_set_text_honours_binding_policy(purify, tmp_path):
    project = purify["project"]
    assert project("review", "set", "demo", "1:1", "--text", "黑色的火车")[0] == 2  # breaks the binding wording
    spec = tmp_path / "tag.json"
    spec.write_text(json.dumps({"label": "随意", "kind": "content", "binding_policy": "ignore"}), encoding="utf-8")
    assert project("tags", "define", "demo", "loose", "--input", spec)[0] == 0
    assert project("tags", "set", "demo", "b1", "--tag", "loose")[0] == 0
    code, _, err = project("review", "set", "demo", "1:1", "--text", "黑色的火车")
    assert code == 0, err


def test_review_init_validates_tracks(purify, tmp_path):
    project = purify["project"]
    plan = tmp_path / "bad.json"
    base = {"blocks": ["b1"], "core": "channel:p1", "alternatives": ["channel:p2"]}
    for extra, expected in (({"block_alternatives": {"b1": "channel:p2"}}, "block_alternatives"),
                            ({"block_alternatives": {"b2": ["channel:p2"]}}, "block_alternatives"),
                            ({"block_alternatives": []}, "block_alternatives"),
                            ({"overrides": {"b1": ["channel:p2"]}}, "overrides"),
                            ({"alternatives": "channel:p2"}, "alternatives")):
        plan.write_text(json.dumps({**base, **extra}), encoding="utf-8")
        code, _, err = project("review", "init", "demo", "--plan", plan)
        assert code == 2 and expected in err, (extra, err)
    plan.write_text(json.dumps({**base, "block_alternatives": {"b1": ["channel:p2"]}}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    assert project("review", "status", "demo")[0] == 0


def test_add_blocks_keeps_excluded_plan_blocks(purify, tmp_path):
    project = purify["project"]
    plan = tmp_path / "b2.json"
    plan.write_text(json.dumps({"blocks": ["b2"], "core": "channel:p1", "alternatives": ["channel:p2"]}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", plan)[0] == 0
    token = project("source", "history", "demo")[1]["token"]
    patch = tmp_path / "patch.json"
    operations = [{"id": "2:0", "op": "exclude"}, {"kind": "block", "id": "b2", "op": "exclude"}]
    patch.write_text(json.dumps({"expected": token, "operations": operations}), encoding="utf-8")
    code, result, err = project("source", "apply", "demo", patch)
    assert code == 0, err
    assert project("review", "add-blocks", "demo", "--block", "b1")[1] == {"added": ["b1"], "total": 2}
    assert [b["block"] for b in project("review", "status", "demo")[1]["blocks"]] == ["b1"]
    token = result["token"]
    for pid in reversed(result["patches"]):
        code, reverted, err = project("source", "revert", "demo", pid, "--expected", token)
        assert code == 0, err
        token = reverted["token"]
    assert [b["block"] for b in project("review", "status", "demo")[1]["blocks"]] == ["b1", "b2"]


def test_stale_candidate_can_be_confirmed_after_review_and_still_respects_bindings(purify):
    from emt.database import Store

    pb, project = purify["pb"], purify["project"]
    assert send(pb, {"rows": [{"rule": "train", "id": "1:0", "status": "clear", "reason": "含列车"},
                              {"rule": "train", "id": "1:1", "status": "conflict", "reason": "需裁决"}]})[0] == 0
    # Add a matching term so 1:0's candidate becomes stale (source text contains 橋).
    with Store(project.db()) as store:
        store.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"}, actor="user")
    preview = project("review", "inspect", "demo", "--block", "b1", "--row", "1:0")[1]
    assert not preview["ready"] and preview["stale"] == ["1:0"]
    assert any("译文依据已变" in p for p in preview["problems"])
    # Default confirm still refuses stale candidates.
    code, _, err = project("review", "confirm", "demo", "--block", "b1", "--row", "1:0")
    assert code == 2 and "译文依据已变" in err
    # Explicit --allow-stale still refuses unresolved binding conflicts on 1:1.
    code, _, err = project("review", "confirm", "demo", "--block", "b1", "--allow-stale")
    assert code == 2 and "需要用户裁决" in err
    # Single-row --allow-stale succeeds on 1:0 (whose binding is clear) and records a consistent final text.
    code, confirmed, err = project("review", "confirm", "demo", "--block", "b1", "--row", "1:0", "--allow-stale")
    assert code == 0 and confirmed["newly_decided"] == 1, err
    assert project("review", "check", "demo", "--block", "b1", "--row", "1:0")[0] == 0
    # Adopting a stale alternative via review set also produces a consistent final decision.
    assert project("review", "rule", "demo", "train", "--reason", "确认")[0] == 0
    with Store(project.db()) as store:
        store.put_knowledge("term:列車", None, {"source": "列車", "target": "列车"}, actor="user")
    assert project("review", "set", "demo", "1:1", "--use", "channel:p2")[0] == 0
    assert project("review", "check", "demo", "--block", "b1")[0] == 0
    assert project("end", "show", "demo")[1]["rows"][0]["consistent"] is True
    assert project("end", "show", "demo")[1]["rows"][1]["consistent"] is True
