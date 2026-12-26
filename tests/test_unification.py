import json

import pytest

from conftest import call, launch, write_jsonl


def run(d, *args, as_json=True):
    """(exit code, payload) of a launcher command; with ``as_json=False``, its printed text instead."""
    if as_json:
        return call(d, *args)
    code, out, err = launch(d, *args)
    return code, out or err


def send(d, command, content, *extra, as_json=True):
    (d / "x.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return run(d, *command.split(), *extra, "x.json", as_json=as_json)


def ev(name="bridge"):
    return {"searches": [name], "review": "逐处核对"}


@pytest.fixture
def work(project):
    """A complete reader 'ra', a complete rules harness 'ca', an incomplete reader 'rb', and the coordinator."""
    base = project.root / "harnesses" / "demo"
    for hid in ("ra", "rb"):
        assert project("harness", "create", "demo", "reading", "--id", hid)[0] == 0
    ra = base / "stage-2-reading" / "harness-ra"
    for block, ref in (("b1", "1:0"), ("b2", "2:0")):
        content = {"block": block, "summary": f"{block} 的梗概", "refs": [ref], "findings": []}
        assert send(ra, "submit reading", content, as_json=False)[0] == 0
    assert send(ra, "submit world", {"topic": "people", "title": "人物", "entries": [
        {"status": "observed", "note": "ミナ过桥", "refs": ["1:0"]}]}, as_json=False)[0] == 0
    rb = base / "stage-2-reading" / "harness-rb"
    content = {"block": "b1", "summary": "只读了一块", "refs": ["1:0"], "findings": []}
    assert send(rb, "submit reading", content, as_json=False)[0] == 0
    assert project("harness", "create", "demo", "rules", "--id", "ca", "--from", "ra")[0] == 0
    ca = base / "stage-3-rules" / "harness-ca"
    launch(ca, "search", "橋", "--save", "bridge")
    rule = {"id": "rep", "status": "confirmed", "scope": "全作", "note": "桥的回声", "refs": ["1:0"],
            "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "橋"}], "evidence": ev()}
    assert send(ca, "submit consistency", {"topic": "rep", "title": "复现", "type": "exact_repetition", "rules": [rule]})[0] == 0
    for t in ("concept_consistency", "difference_protection", "information_reveal"):
        assert send(ca, "submit consistency", {"topic": t, "title": t, "type": t, "rules": [],
                                               "empty_reason": "未发现", "evidence": ev()})[0] == 0
    assert send(ca, "submit style", {"topic": "overall", "title": "整体", "kind": "translation", "subject": "全作",
                                     "entries": [{"id": "s1", "status": "proposed", "scope": "叙述", "note": "短句",
                                                  "refs": ["1:0"], "evidence": ev()}]})[0] == 0
    assert send(ca, "submit style", {"topic": "voice", "title": "声口", "kind": "voice", "subject": "全员", "entries": [],
                                     "empty_reason": "无", "evidence": ev()})[0] == 0
    assert project("harness", "create", "demo", "unification", "--id", "u")[0] == 0
    return {"u": base / "stage-4-unification" / "harness-u", "project": project}


def shared_rule(**overrides):
    data = {"id": "rep", "type": "exact_repetition", "status": "adopted", "scope": "全作", "note": "桥的回声",
            "refs": ["1:0"], "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "橋"}],
            "sources": ["ca:rep"], "visibility": {"spoiler_free": True}}
    data.update(overrides)
    return {"key": "rule:rep", "data": data}


def test_gather_inclusion(work):
    u = work["u"]
    world = run(u, "gather", "world")[1]["harnesses"]
    by = {h["harness"]: h for h in world}
    assert by["ra"]["included"] and by["ra"]["items"][0]["key"] == "ra:people#0"
    assert not by["rb"]["included"] and any("未齐" in p for p in by["rb"]["problems"])
    consistency = run(u, "gather", "consistency")[1]["harnesses"]
    assert consistency[0]["included"] and consistency[0]["items"][0]["key"] == "ca:rep"
    assert "对象 全作" in launch(u, "gather", "style")[1]


def test_gather_keeps_admission_and_the_right_record_on_filtered_pages(work):
    from conftest import launch_process
    u = work["u"]
    args = ("gather", "reading", "--block", "b1", "--limit", "1")
    code, first, err = launch_process(u, *args)
    assert code == 0, err
    assert "ra：纳入" in first and "ra:b1 #" in first and "rb:" not in first and "b2" not in first
    assert "下一页：--page 2 --limit 1" in first
    second = launch(u, *args, "--page", "2")[1]
    assert "rb：未纳入" in second and "rb:b1 #" in second and "下一页" not in second
    assert "ra:b1" not in second and "只读了一块" in second
    exact = run(u, "gather", "reading", "--key", "ra:b2")[1]["harnesses"]
    assert len(exact) == 1 and len(exact[0]["submissions"]) == 1
    assert exact[0]["submissions"][0]["key"] == "b2"
    assert exact[0]["submissions"][0]["id"] == exact[0]["items"][0]["record"]
    assert "ca:rep" in launch(u, "gather", "consistency", "--block", "b2")[1]  # member, not ref
    assert "ra:people#0" in launch(u, "gather", "world", "--key", "ra:people#0")[1]
    assert launch(u, "gather", "world", "--block", "missing")[0] == 2
    assert launch(u, "gather", "reading", "--all")[1].count(" #") == 3
    assert launch(u, *args, "--page", "3")[0] == 2
    assert launch(u, *args, "--all")[0] == 2
    assert "style/voice（无条目）" in launch(u, "gather", "style")[1]


def test_shared_lookup_returns_only_the_selected_content(work):
    u = work["u"]
    assert send(u, "put", shared_rule())[0] == 0
    for name in ("first", "second"):
        assert send(u, "put", {"key": f"world:{name}", "data": {"title": "桥", "body": f"正文{name}"}})[0] == 0
    index = launch(u, "shared")[1]
    assert "world:first" in index and "rule:rep" in index and "正文" not in index
    assert "正文first" in launch(u, "shared", "--key", "world:first")[1]
    assert "正文second" not in launch(u, "shared", "--key", "world:first")[1]
    assert launch(u, "shared", "rule", "--key", "world:first")[0] == 2
    assert "桥的回声" in launch(u, "shared", "--block", "b2")[1]
    assert "正文second" in launch(u, "shared", "world", "--limit", "1", "--page", "2")[1]
    assert launch(u, "shared", "--all")[1].count("正文") == 2


def test_put_validation(work):
    u = work["u"]
    assert send(u, "put", shared_rule())[0] == 0
    code, reply = send(u, "put", shared_rule(visibility=None))
    assert code == 1 and any("visibility" in p for p in reply["problems"])
    code, reply = send(u, "put", shared_rule(status="unresolved", target={"status": "binding", "text": "桥"}))
    assert code == 1 and any("只有 adopted" in p for p in reply["problems"])
    reveal = {"key": "rule:secret", "data": {
        "id": "secret", "type": "information_reveal", "status": "adopted", "scope": "s", "note": "n", "refs": ["2:0"],
        "sources": [], "visibility": {"reveal_after": "b1"},
        "reveal": {"routes": [], "characters": [], "after": "b2", "condition": "c"}}}
    code, reply = send(u, "put", reveal)
    assert code == 1 and any("早于揭示块 b2" in p for p in reply["problems"])
    reveal["data"]["visibility"] = {"reveal_after": "b2"}
    assert send(u, "put", reveal)[0] == 0
    code, reply = send(u, "put", {"key": "synopsis:b1", "data": {"summary": "x", "refs": ["2:0"], "sources": ["ra:b2"]}})
    assert code == 1 and len(reply["problems"]) == 3
    code, _ = send(u, "put", {"key": "meta:style.md", "data": {}})
    assert code == 2


def test_validate_avoid_and_synopsis_coverage(work):
    u = work["u"]
    assert send(u, "put", {"key": "term:橋", "data": {"source": "橋", "target": "桥", "avoid": ["橋梁"]}})[0] == 0
    assert send(u, "put", {"key": "world:people", "data": {"title": "人物", "body": "ミナ走过橋梁"}})[0] == 0
    assert send(u, "put", {"key": "synopsis:b1", "data": {"summary": "过桥", "refs": ["1:0"], "sources": ["ra:b1"]}})[0] == 0
    code, reply = run(u, "validate")
    text = "\n".join(reply["problems"])
    assert code == 1 and "落选译名“橋梁”" in text and "项目梗概缺少 1 块: b2" in text


def test_reconcile_and_user_ruling(work):
    u, project = work["u"], work["project"]
    assert send(u, "put", shared_rule(target={"status": "binding", "text": "桥"}))[0] == 0
    problems = "\n".join(run(u, "reconcile")[1]["problems"])
    assert "未登记去向: ca:rep" in problems and "rule:rep: 没有登记决定" in problems and "ra:people#0" in problems
    code, reply = send(u, "ruling", {"id": "r1", "product": "rule:rep", "category": "user_ruling", "sources": ["ca:rep"],
                                     "reason": "x"})
    assert code == 1 and any("统筹只能登记" in p for p in reply["problems"])
    code, reply = send(u, "ruling", {"id": "r1", "product": "rule:rep", "category": "agreed", "sources": ["zz:rep"],
                                     "reason": "x"})
    assert code == 1 and any("zz:rep 不存在" in p for p in reply["problems"])
    assert send(u, "ruling", {"id": "r1", "product": "rule:rep", "category": "single_verified", "sources": ["ca:rep"],
                              "reason": "回查 1:0 与 2:0"})[0] == 0
    dropped = {"id": "r2", "product": None, "category": "dropped", "reason": "风格条目另行合并",
               "sources": ["ra:people#0", "ca:s1"]}
    assert send(u, "ruling", dropped)[0] == 0
    problems = run(u, "reconcile")[1]["problems"]
    assert problems == ["rule:rep: binding 定文没有用户裁定"]

    question = {"id": "q1", "kind": "consistency", "title": "桥的定文", "question": "定为“桥”吗？", "products": ["rule:rep"],
                "options": [{"id": "yes", "label": "定为桥", "text": "采用“桥”", "sources": ["ca:rep"], "refs": ["1:0"]}]}
    assert send(u, "ask", question)[0] == 0
    assert run(u, "questions")[1]["questions"][0]["state"] == "pending"
    code, out, err = project("unify", "answer", "demo", "q1", "--option", "yes")
    assert code == 0 and out["rulings"] == ["ruling:q.q1.0"], err
    assert run(u, "reconcile")[0] == 0
    assert run(u, "questions")[1]["questions"][0]["state"] == "ruled"
    assert "桥的定文" in launch(u, "questions", "--state", "ruled")[1]
    assert "桥的定文" not in launch(u, "questions", "--state", "pending")[1]
    assert "桥的定文" not in launch(u, "questions", "--block", "b2")[1]
    detail = launch(u, "questions", "q1", "--block", "b1")[1]
    assert "定为“桥”吗？" in detail and "裁定 ruling:q.q1.0" in detail
    assert send(u, "ask", question)[0] == 1  # answered questions cannot change
    assert run(u, "drop", "ruling:q.q1.0")[0] == 2  # nor can the coordinator remove the user's ruling
    assert run(u, "applied", "q1")[0] == 0
    assert run(u, "questions")[1]["questions"][0]["state"] == "applied"
    project("unify", "answer", "demo", "q1", "--text", "改为“橋”音译", "--note", "")
    assert run(u, "questions")[1]["questions"][0]["state"] == "ruled"  # a new answer needs applying again


def test_echoes(work, source_dir):
    write_jsonl(source_dir / "rows" / "b2.jsonl", [
        {"id": "2:0", "type": "text", "speaker_id": None, "text": "三つの橋", "translatable": True},
        {"id": "2:1", "type": "text", "speaker_id": None, "text": "「橋を渡る」と言った。", "translatable": True},
    ])
    assert work["project"]("source", "import", "demo", source_dir)[0] == 0
    groups = run(work["u"], "echoes", "--cross-block")[1]["groups"]
    match = [g for g in groups if g["text"] == "橋を渡る"]
    assert match and match[0]["rows"] == ["1:0", "2:1"] and match[0]["covered_by"] == ["ca:rep"]


def test_current_knowledge_has_no_version_selection(work):
    u,project=work["u"],work["project"]
    assert send(u,"put",{"key":"world:people","data":{"title":"人物","body":"ミナ"}})[0]==0
    assert project("knowledge","check","demo")[0]==0
    first=project("knowledge","list","demo")[1]["items"][0]
    assert "rev" not in first and "version" not in first
    assert send(u,"put",{"key":"world:people","data":{"title":"人物","body":"ミナと橋"}})[0]==0
    current=project("knowledge","list","demo")[1]["items"][0]
    assert current["data"]["body"]=="ミナと橋" and current["token"]!=first["token"]
    assert project("knowledge","freeze","demo")[0]==2


def test_put_registers_the_entrys_evidence(work):
    from emt.database import Store
    from emt.database.dependencies import stale
    u = work["u"]
    assert send(u, "put", shared_rule())[0] == 0
    with Store(work["project"].db()) as s:
        rev = s.knowledge_item("rule:rep")["rev"]
        assert {r[0] for r in s.conn.execute("SELECT key FROM dependency WHERE owner='knowledge:rule:rep' AND kind='source'")} == {"1:0", "2:0"}
        assert stale(s, "knowledge:rule:rep", rev) == []
    row = {"id": "2:0", "op": "replace", "data": {"id": "2:0", "type": "text", "speaker_id": None, "text": "changed"}}
    with Store(work["project"].db()) as s:
        from emt.database import source_delta as sd
        sd.apply(s, [row], sd.version(s))
        assert [d["key"] for d in stale(s, "knowledge:rule:rep", rev)] == ["2:0"]
