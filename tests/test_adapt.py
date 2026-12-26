import json

from conftest import review_before_translation, edit_row, launch_process
from emt.database import Store, translations as tr
from emt.workflows import products
from test_translate import work, put, run, submit as submit_translation, rows as translation


def rewrite(w, task, body):
    packet = run(w, "packet", task)[1]
    (w / "d.txt").write_text(body, encoding="utf-8")
    code, reply = run(w, "submit", task, "d.txt", "--expected-inputs", packet["input_signature"])
    assert code == 0, reply
    return packet


def normalize(n, task, blocks):
    packet = run(n, "packet", task)[1]
    (n / "e.json").write_text(json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8")
    return run(n, "submit", task, "e.json", "--expected-inputs", packet["input_signature"])


def block(db, bid):
    with Store(db) as s:
        return s.block(bid), s.rows(bid)


def test_role_launchers_and_plan_checks(make_adapt, tmp_path):
    adapt = make_adapt(knowledge=False)
    w, n, project = adapt["w"], adapt["n"], adapt["project"]
    assert (w / "adapt.py").is_file() and (n / "adapt-normalize.py").is_file()
    assert "emt-adapt-rewrite" in str(list((w / ".claude" / "skills").iterdir())[0])
    assert "adapt" in (w / "AGENTS.md").read_text(encoding="utf-8")
    assert launch_process(n, "status", script=n / "adapt-normalize.py")[0] == 0
    assert project("harness", "create", "demo", "adapt", "--id", "x")[0] == 2  # role required
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"editions": [{"id": "kids", "rewrite": "n", "normalize": "w"}], "tasks": "auto", "blocks": ["b1"]}))
    assert "rewrite 角色" in project("adapt", "init", "demo", "--plan", bad)[2]
    bad.write_text(json.dumps({"editions": [{"id": "kids", "rewrite": "w", "normalize": "n"}],
                               "tasks": [{"id": "x", "edition": "kids", "blocks": ["b1"]}, {"id": "y", "edition": "kids", "blocks": ["b1", "b2"]}]}))
    assert "已在本版本的另一个任务里" in project("adapt", "init", "demo", "--plan", bad)[2]
    assert project("adapt", "add-blocks", "demo", "--block", "b1")[1]["added"] == 0


def test_rewrite_then_normalize_adds_edition_blocks(adapt):
    w, n, project, db = adapt["w"], adapt["n"], adapt["project"], adapt["db"]
    assert run(w, "status")[1]["tasks"][0]["state"] == "pending"
    packet = rewrite(w, "kids.b1", "ミナは橋を渡った。\n\nミナ：列車が来る。")
    assert packet["source"] == "ミナ：橋を渡る\n\n黒い列車\n二行目"  # 003 is a blank nameplate
    with Store(db) as s:
        assert s.current_block_text("b1", "adapt:kids", "ja")["body"].startswith("ミナは")
    assert run(n, "status")[1]["tasks"][0]["state"] == "draft"
    assert run(n, "packet", "kids.b1")[1]["original"][0]["rows"][0]["id"] == "1:0"

    code, reply = normalize(n, "kids.b1", [{"rows": [{"type": "narration", "speaker_id": "999", "text": "x"},
                                                     {"type": "text", "speaker_id": None, "text": "y", "derived_from": ["2:0"]}]}])
    assert code == 1 and any("999" in p for p in reply["problems"]) and any("derived_from" in p for p in reply["problems"])
    code, reply = normalize(n, "kids.b1", [{"title": "橋", "rows": [
        {"type": "narration", "speaker_id": None, "text": "ミナは橋を渡った。", "derived_from": ["1:0"]},
        {"type": "dialogue", "speaker_id": "001", "text": "列車が来る。"}]}])
    assert code == 0 and reply["blocks"] == ["b1.kids"]
    info, rows = block(db, "b1.kids")
    assert info["edition"] == "kids" and info["derived_from"] == ["b1"] and info["visible"] == [] and info["title"] == "橋"
    assert [(r["id"], r.get("derived_from")) for r in rows] == [("b1.kids:0001", ["1:0"]), ("b1.kids:0002", None)]
    assert run(n, "status")[1]["tasks"][0]["state"] == "normalized"
    assert project("adapt", "check", "demo")[0] == 1  # kids.b2 is still pending
    with Store(db) as s:  # edition blocks need their own synopsis, and no other stage 2-4 work
        work = [(r["owner"], r["kind"]) for r in s.conn.execute("SELECT owner,kind FROM work_item WHERE key='b1.kids'")]
        assert work == [("", "synopsis")]
        assert not s.conn.execute("SELECT 1 FROM impact WHERE key LIKE 'b1.kids%'").fetchone()

    # Splitting b2 into two blocks: the edition follows the original DAG (b2 sees b1).
    rewrite(w, "kids.b2", "三つの橋。")
    assert normalize(n, "kids.b2", [{"rows": [{"type": "text", "speaker_id": None, "text": "三つの"}]},
                                    {"rows": [{"type": "text", "speaker_id": None, "text": "橋。"}]}])[1]["blocks"] == ["b2.kids", "b2.kids.2"]
    assert block(db, "b2.kids")[0]["visible"] == ["b1.kids"]
    assert block(db, "b2.kids.2")[0]["visible"] == ["b1.kids", "b2.kids"]
    assert block(db, "b1.kids")[0]["order"] < block(db, "b2.kids")[0]["order"] < block(db, "b2.kids.2")[0]["order"]
    assert project("adapt", "check", "demo")[0] == 0

    # Renormalizing keeps row ids by position; an original edit makes the task stale.
    normalize(n, "kids.b1", [{"rows": [{"type": "text", "speaker_id": None, "text": t} for t in ("一", "二", "三")]}])
    assert [r["id"] for r in block(db, "b1.kids")[1]] == ["b1.kids:0001", "b1.kids:0002", "b1.kids:0003"]
    normalize(n, "kids.b1", [{"rows": [{"type": "text", "speaker_id": None, "text": "一"}]}])
    assert [r["id"] for r in block(db, "b1.kids")[1]] == ["b1.kids:0001"]
    edit_row(db, "1:0", text="橋を渡った")
    assert run(n, "status")[1]["tasks"][0]["state"] == "stale"


def test_editions_reuse_knowledge_translate_and_export_apart(adapt, tmp_path):
    w, n, project, db = adapt["w"], adapt["n"], adapt["project"], adapt["db"]
    rewrite(w, "kids.b1", "ミナは橋を渡った。")
    normalize(n, "kids.b1", [{"rows": [{"type": "narration", "speaker_id": None, "text": "ミナは橋を渡った。", "derived_from": ["1:0"]},
                                       {"type": "dialogue", "speaker_id": "001", "text": "列車だ。"}]}])
    u = project.root / "harnesses" / "demo" / "stage-4-unification" / "harness-u"
    assert any(t["key"] == "b1.kids" for t in run(u, "status")[1]["pending"])
    put(u, "synopsis:b1.kids", {"summary": "米娜走过桥", "refs": ["b1.kids:0001"], "sources": []})
    assert not any(t["key"] == "b1.kids" for t in run(u, "status")[1]["pending"])
    plan = tmp_path / "loop.json"
    plan.write_text(json.dumps({"tasks": [{"id": "t1", "block": "b1.kids"}]}), encoding="utf-8")
    review_before_translation(project)
    assert project("loop", "init", "demo", "--plan", plan)[0] == 0
    assert project("harness", "create", "demo", "translate", "--id", "p1")[0] == 0
    assert project("loop", "channel", "demo", "p1")[0] == 0
    p1 = project.root / "harnesses" / "demo" / "stage-5-translate" / "harness-p1"
    packet = work(p1, "packet", "b1.kids")[1]
    assert "world" not in packet
    assert [wd["name"] for wd in work(p1, "world", "--at", "b1.kids")[1]["world"]] == ["bridge"]
    assert submit_translation(p1, translation("b1.kids", {"b1.kids:0001": "古过了桥。", "b1.kids:0002": "是列车。"}))[0] == 0

    with Store(db) as s:
        def consistent():
            return {r["row"]: r["consistent"] for r in tr.list_rows(s, block="b1.kids")}
        assert all(consistent().values())
        fact = s.knowledge_item("world:bridge")["data"]
        s.put_knowledge("world:bridge", None, {**fact, "body": "八座桥"})
        found = consistent()
        with s.tx("test", "test.oracle", "read"):
            assert found == {r["row"]: r["consistent"] for r in tr.list_rows(s, block="b1.kids")}
        assert all(found.values())
        assert products.summary(s)["total"] == 3 and products.summary(s, edition="kids")["total"] == 2
        assert [r["id"] for r in products.view(s, block="b1.kids")["rows"]] == ["b1.kids:0001", "b1.kids:0002"]

    put(u, "world:original", {"title": "原版前情", "body": "仅原版可见的情节", "visibility": {"reveal_after": "b1"}})
    assert {wd["name"] for wd in work(p1, "world", "--at", "b1.kids")[1]["world"]} == {"bridge", "original"}
    spec = tmp_path / "restricted.json"
    spec.write_text(json.dumps({"label": "原版", "kind": "content"}), encoding="utf-8")
    assert project("tags", "define", "demo", "restricted", "--input", spec)[0] == 0
    assert project("tags", "set", "demo", "b1", "--tag", "restricted")[0] == 0
    assert project("tags", "set", "demo", "b1.kids")[0] == 0
    assert work(p1, "block", "b1.kids")[0] == 0
    assert work(p1, "block", "b1")[0] == 2
    assert [wd["name"] for wd in work(p1, "world", "--at", "b1.kids")[1]["world"]] == ["bridge"]


def test_rewrite_packet_carries_tags_and_guides_as_text(adapt, tmp_path):
    from conftest import launch
    w, n, project = adapt["w"], adapt["n"], adapt["project"]
    spec = tmp_path / "verse.json"
    spec.write_text(json.dumps({"label": "诗行", "kind": "register"}), encoding="utf-8")
    assert project("tags", "define", "demo", "verse", "--input", spec)[0] == 0
    assert project("tags", "set", "demo", "b1", "--tag", "verse")[0] == 0
    body = tmp_path / "kids.md"
    body.write_text("# 儿童版\n\n用浅白的词。", encoding="utf-8")
    assert project("guide", "set", "demo", "kids", "--stage", "adapt.rewrite", "--stage", "adapt.normalize",
                   "--body", body)[0] == 0
    packet = run(w, "packet", "kids.b1")[1]
    assert [t["tag"] for t in packet["tags"]] == ["verse"] and [g["guide"] for g in packet["briefing"]] == ["kids"]
    code, text, _ = launch(w, "packet", "kids.b1")
    assert code == 0 and text.startswith("# 改写任务 kids.b1（版本 kids，原作块 b1）")
    assert "标签：诗行(verse)" in text and "用浅白的词。" in text and "ミナ：橋を渡る" in text
    assert f"--expected-inputs {packet['input_signature']}" in text and "{" not in text
    rewrite(w, "kids.b1", "ミナは橋を渡った。")
    code, text, _ = launch(n, "packet", "kids.b1")
    assert code == 0 and "# 改写稿\n\nミナは橋を渡った。" in text and "1:0 | text | 001 | ミナ | 橋を渡る" in text
    assert "说话人：001 ミナ、003 （无名）" in text and "交稿命令：python ./adapt-normalize.py submit kids.b1" in text
    assert "{" not in text.split("交稿格式")[0]
