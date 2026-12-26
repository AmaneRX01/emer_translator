import json

from conftest import write_jsonl
from emt.database import Store
from test_unification import run, send, work


def test_append_command_rejects_whole_batch_with_an_edit(project, tmp_path):
    token = project("source", "history", "demo")[1]["token"]
    payload = tmp_path / "more.json"
    new_row = {"op": "add", "id": "new", "block": "b1",
               "data": {"id": "new", "type": "text", "speaker_id": None, "text": "追加"}}
    actions = [new_row, {"op": "exclude", "id": "1:0"}]
    payload.write_text(json.dumps({"expected": token, "operations": actions}), encoding="utf-8")
    assert project("source", "append", "demo", payload)[0] != 0
    assert project("source", "history", "demo")[1]["token"] == token
    payload.write_text(json.dumps({"expected": token, "operations": [new_row]}), encoding="utf-8")
    assert project("source", "append", "demo", payload)[0] == 0
    assert project("source", "append", "demo", payload)[0] != 0



def test_append_then_resume_the_same_worklists(work, source_dir):
    project, coordinator = work["project"], work["u"]
    stages = coordinator.parent.parent
    reader = stages / "stage-2-reading" / "harness-ra"
    rules = stages / "stage-3-rules" / "harness-ca"
    assert project("harness", "create", "demo", "reading", "--id", "limited", "--block", "b1")[0] == 0
    limited = reader.parent / "harness-limited"
    with (source_dir / "blocks.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"id": "b3", "order": 3, "visible": ["b1", "b2"]}) + "\n")
    write_jsonl(source_dir / "rows" / "b3.jsonl", [{"id": "3:0", "type": "text", "text": "続き", "speaker_id": None}])
    assert project("source", "import", "demo", source_dir)[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[0] == "梗概 2/3，未提交 b3"
    assert run(limited, "status", as_json=False)[1].splitlines()[0] == "梗概 0/1，未提交 b1"
    gathered = run(coordinator, "gather", "reading", "--harness", "ra")[1]["harnesses"][0]
    assert gathered["included"] and len(gathered["items"]) == 2
    check = run(rules, "status")[1]["pending"][0]
    assert check["key"] == "b3" and run(rules, "search", "続き")[1]["hits"]
    assert run(coordinator, "status")[1]["pending"][0]["key"] == "b3"
    assert run(rules, "finish-block", "b3", "--ticket", str(check["ticket"]), "--note", "沿用")[0] != 0
    reading = {"block": "b3", "summary": "后续", "refs": ["3:0"], "findings": []}
    assert send(reader, "submit reading", reading, as_json=False)[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[-1] == "本阶段交付齐全"
    assert run(rules, "finish-block", "b3", "--ticket", str(check["ticket"]), "--note", "沿用原规则")[0] == 0
    assert run(rules, "status")[1]["complete"]
    synopsis = {"key": "synopsis:b3", "data": {"summary": "后续", "refs": ["3:0"], "sources": ["ra:b3"]}}
    assert send(coordinator, "put", synopsis)[0] == 0
    assert run(coordinator, "status")[1]["pending"] == []

    # Additional lines in an existing block reopen exactly that block.
    with (source_dir / "rows" / "b2.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"id": "2:1", "type": "text", "text": "又一行", "speaker_id": None}) + "\n")
    assert project("source", "import", "demo", source_dir)[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[0] == "梗概 2/3，未提交 b2"
    assert [i["key"] for i in run(rules, "status")[1]["pending"]] == ["b2"]


def test_coordinator_returns_exact_submissions_and_shared_work(work):
    u = work["u"]
    reader = u.parent.parent / "stage-2-reading" / "harness-ra"
    def submission(kind):
        return run(u, "gather", kind, "--harness", "ra")[1]["harnesses"][0]["submissions"][0]

    original = submission("reading")
    assert run(u, "reopen", str(original["id"]), "--reason", "这块少写了关键事件")[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[0] == f"梗概 1/2，未提交 {original['key']}"
    with Store(work["project"].db()) as store:
        assert store.artifact("ra", "reading", original["key"]) is None
        assert store.artifact("ra", "reading", original["key"], version=1)["id"] == original["id"]
    content = {"block": "b1", "summary": "新的梗概", "refs": ["1:0"], "findings": []}
    assert send(reader, "submit reading", content, as_json=False)[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[-1] == "本阶段交付齐全"
    world = {"topic": "second", "title": "另一篇", "entries": [{"status": "observed", "note": "依据", "refs": ["1:0"]}]}
    assert send(reader, "submit world", world, as_json=False)[0] == 0
    old = submission("world")
    assert old["key"] == "people"
    assert run(u, "reopen", str(old["id"]), "--reason", "人物关系需要重查")[0] == 0
    status = run(reader, "status", as_json=False)[1].splitlines()
    assert status[1] == "world 1 篇：second" and status[-1] == "本阶段尚未完成"
    assert "待办 world/people" in status[2] and status[2].endswith("人物关系需要重查")
    assert submission("world")["key"] == "second"
    assert send(reader, "submit world", {**world, "topic": "people"}, as_json=False)[0] == 0
    assert run(reader, "status", as_json=False)[1].splitlines()[-1] == "本阶段交付齐全"
    assert run(u, "reopen", str(old["id"]), "--reason", "过期的退回请求")[0] != 0

    rules = u.parent.parent / "stage-3-rules" / "harness-ca"
    styles = run(u, "gather", "style", "--harness", "ca")[1]["harnesses"][0]["submissions"]
    voice = next(s for s in styles if s["key"] == "voice")
    assert run(u, "reopen", str(voice["id"]), "--reason", "重查声口")[0] == 0
    assert run(rules, "status")[1]["pending"][0]["key"] == "voice"
    replacement = {"topic": "voice", "title": "声口", "kind": "voice", "subject": "全员", "entries": [],
                   "empty_reason": "已核对", "evidence": {"searches": ["bridge"], "review": "重查原文"}}
    assert send(rules, "submit style", replacement)[0] == 0 and run(rules, "status")[1]["complete"]

    for key, data in (("world:people", {"title": "人物", "body": "人物介绍"}),
                      ("guide:voice/hero", {"body": "# 人物口吻", "stages": ["translate"]})):
        item = {"key": key, "data": data}
        assert send(u, "put", item)[0] == 0
        assert run(u, "reopen-shared", key, "--reason", "需要重做")[0] == 0
        assert key not in [i["key"] for i in run(u, "shared")[1]["items"]]
        assert run(u, "status")[1]["pending"][0]["reason"] == "需要重做"
        assert send(u, "put", item)[0] == 0 and run(u, "status")[1]["pending"] == []
        assert key in [i["key"] for i in run(u, "shared")[1]["items"]]
