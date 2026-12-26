import json

import pytest

from conftest import confirm_bindings, call, launch, invoke


def run(d, *args):
    return call(d, *args)


def work_raw(d, *args):
    from emt.main import main
    project = d.parent.parent.name
    root = d.parents[3]
    argv = ["loop", "work", project, d.name.removeprefix("harness-"), *args]
    return invoke(main, argv, cwd=root)


def work(d, *args):
    code, out, err = work_raw(d, *args, "--json")
    return code, json.loads(out) if out.strip() else err


def put(u, key, data):
    (u / "e.json").write_text(json.dumps({"key": key, "data": data}, ensure_ascii=False), encoding="utf-8")
    code, reply = run(u, "put", "e.json")
    assert code == 0, reply


def rows(block, texts, k="v1"):
    return {"block": block, "rows": [{"id": i, "target": t} for i, t in texts.items()]}


def submit(d, data):
    code, task = work(d, "dispatch", data["block"])
    if code:
        return code, task
    (d / task["reply_file"]).write_text(json.dumps({"rows": data["rows"]}, ensure_ascii=False), encoding="utf-8")
    return work(d, "submit", task["reply_file"])


@pytest.fixture
def loop(project, tmp_path):
    base = project.root / "harnesses" / "demo"
    assert project("harness", "create", "demo", "unification", "--id", "u")[0] == 0
    u = base / "stage-4-unification" / "harness-u"
    put(u, "term:橋", {"source": "橋", "target": "桥"})
    put(u, "rule:train", {"id": "train", "type": "exact_repetition", "status": "adopted", "scope": "s", "note": "n",
                          "refs": ["1:1"], "members": [{"id": "1:0", "quote": "橋"}, {"id": "1:1", "quote": "列車"}],
                          "sources": [], "visibility": {"spoiler_free": True}, "target": {"status": "binding", "text": "列车"}})
    for b, r in (("b1", "1:0"), ("b2", "2:0")):
        put(u, f"synopsis:{b}", {"summary": f"{b} 梗概", "refs": [r], "sources": []})
    assert project("knowledge", "check", "demo")[0] == 0
    confirm_bindings(u)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"knowledge": "v1", "tasks": [{"id": "t1", "block": "b1"}, {"id": "t2", "block": "b2"}],
                                "checks": {"residual": "[ぁ-ゖァ-ヺ]"}}), encoding="utf-8")
    assert project("loop", "init", "demo", "--plan", plan)[0] == 0
    assert project("harness", "create", "demo", "translate", "--id", "p1")[0] == 0
    p1 = base / "stage-5-translate" / "harness-p1"
    return {"project": project, "u": u, "p1": p1}


GOOD_B1 = {"1:0": "过桥的列车", "1:1": "黑色列车\n第二行"}


def test_worker_can_find_translate_and_submit_its_own_block(loop):
    from conftest import launch_process
    from emt.stages import get
    d, project = loop["p1"], loop["project"]
    commands = {"status", "packet", "world", "synopsis", "search", "block", "submit", "board", "ask", "reply", "ack"}
    assert set(get("translate").commands) == commands
    assert launch(d, "packet")[0] == 2
    project("loop", "channel", "demo", "p1")
    assert "packet b1" in launch(d, "status")[1]
    put(loop["u"], "world:visible", {"title": "列车", "body": "三节车厢", "visibility": {"spoiler_free": True}})
    put(loop["u"], "world:later", {"title": "终点站", "body": "终点才揭示", "visibility": {"reveal_after": "b2"}})
    code, packet, _ = launch_process(d, "packet")
    assert code == 0 and "1:0 | text" in packet
    reply_file = packet.strip().splitlines()[-1].split(" submit ")[1]
    assert launch_process(d, "world", "--at", "b1")[1].strip() == "## 列车\n三节车厢"
    assert launch(d, "world", "--at", "b2")[0] == 2
    assert "1:0" in launch(d, "search", "橋", "--at", "b1")[1]
    assert launch(d, "block", "b2")[0] == 2
    (d / reply_file).write_text(json.dumps({"rows": rows("b1", GOOD_B1)["rows"]}), encoding="utf-8")
    assert launch_process(d, "submit", reply_file)[0] == 0
    assert "packet b2" in launch(d, "status")[1]
    assert call(d, "synopsis", "--at", "b1") == (0, "（本块没有更早的前文）")
    code, text = call(d, "synopsis", "b2", "--at", "b1")
    assert code == 2 and "不在 b1 的前文视野内" in text
    assert launch(d, "synopsis", "--at", "b2")[1] == "b1 | b1 梗概\n"
    assert launch(d, "submit", reply_file)[0] == 0
    code, packet, _ = launch(d, "packet", "b2")
    assert code == 0
    reply_file = packet.strip().splitlines()[-1].split(" submit ")[1]
    put(loop["u"], "term:橋", {"source": "橋", "target": "大桥"})
    (d / reply_file).write_text(json.dumps({"rows": [{"id":"2:0","target":"三座桥"}]}), encoding="utf-8")
    assert launch(d, "submit", reply_file)[0] == 2
    assert "packet b1" in launch(d, "status")[1]  # previously submitted B1 also needs review
    for cmd in ("dispatch", "info", "brief", "context", "edit", "resolve", "meta", "glossary", "guides", "rules"):
        assert launch(d, cmd)[0] == 2
    assert launch(d, "packet", "--json")[0] == 2
    settings = json.loads((d / ".claude/settings.json").read_text(encoding="utf-8"))
    assert set(settings["permissions"]["allow"]) == {*(f"Bash(python ./translate.py {cmd}:*)" for cmd in commands),
        "Read(./translation/**)", "Write(./translation/**)", "Edit(./translation/**)"}
    for file in ("AGENTS.md", "CLAUDE.md", ".agents/skills/emt-translate/SKILL.md"):
        prompt = (d / file).read_text(encoding="utf-8")
        assert all(cmd in prompt for cmd in commands) and "dispatch" not in prompt


def test_mixed_speakers_and_original_line_breaks_reach_the_worker_once(loop):
    from conftest import edit_row, launch_process
    d, project = loop["p1"], loop["project"]
    edit_row(project.db(), "1:0", type="mixed", text="語り。\n《声》\n終り。", segments=[
        {"type": "narration", "start": 0, "end": 4},
        {"type": "inner_voice", "start": 4, "end": 7, "speaker_id": None, "speaker_name": "船長"},
        {"type": "narration", "start": 7, "end": 11, "speaker_id": "003"}])
    assert project("loop", "channel", "demo", "p1")[0] == 0
    for args in (("packet",), ("block", "b1"), ("search", "《声》", "--at", "b1")):
        code, text, err = launch_process(d, *args)
        assert code == 0, err
        assert ("[分段 narration | 001] 語り。\n    [分段 inner_voice | - | 船長] 《声》"
                "[分段 narration | 003]\n    終り。") in text
        assert text.count("《声》") == 1


def test_worker_keeps_diagnostics_short_without_losing_row_ids(loop):
    d, project = loop["p1"], loop["project"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    status = launch(d, "status")[1]
    assert len(status) < 80 and "packet b1" in status and "b2" not in status
    code, packet, err = launch(d, "packet")
    assert code == 0, err
    assert "定文" in packet and "列车" in packet and "1:0" in packet and "1:1" in packet
    path = packet.strip().split(" submit ")[-1]
    (d / path).write_text('{"rows":[]}', encoding="utf-8")
    code, text, err = launch(d, "submit", path)
    assert code == 1 and not err
    assert text.splitlines() == ["未入库 b1：", "- 1:0、1:1: 缺少译文"]
    assert work(d, "submit", path)[1]["problems"] == ["1:0: 缺少译文", "1:1: 缺少译文"]
    (d / path).write_text(json.dumps({"rows": rows("b1", GOOD_B1)["rows"]}), encoding="utf-8")
    code, text, err = launch(d, "submit", path)
    assert code == 0 and not err and len(text) < 40 and "已入库 b1" in text


def test_synopsis_pages_start_at_recent_end_and_exclude_the_current_block(loop):
    from conftest import edit_source
    from emt.database import Store
    d, project = loop["p1"], loop["project"]
    ids = [f"b{i}" for i in range(1, 25)]
    edit_source(project.db(), [{"kind": "block", "op": "add", "id": bid,
                                "data": {"id": bid, "order": i + 1, "visible": ids[:i]}}
                               for i, bid in enumerate(ids) if i >= 2] +
                              [{"op": "add", "id": "24:0", "block": "b24",
                                "data": {"id": "24:0", "type": "text", "speaker_id": None, "text": "終"}}])
    with Store(project.db()) as store:
        for bid in ids[2:]:
            store.put_knowledge(f"synopsis:{bid}", None, {"summary": f"{bid} 梗概"})
    assert project("loop", "add-blocks", "demo", "--block", "b24")[0] == 0
    assert project("loop", "remove-blocks", "demo", "--block", "b1", "--block", "b2")[0] == 0
    assert project("loop", "channel", "demo", "p1")[0] == 0
    recent = launch(d, "synopsis", "--at", "b24")[1].splitlines()
    assert recent[0] == "b4 | b4 梗概" and recent[-2] == "b23 | b23 梗概" and "下一页：--page 2" in recent[-1]
    earlier = launch(d, "synopsis", "--page", "2")[1].splitlines()
    assert len(earlier) == 3 and earlier[0] == "b1 | b1 梗概"
    assert launch(d, "synopsis", "--all")[1].splitlines() == earlier + recent[:-1]
    assert launch(d, "synopsis", "--at", "b24", "b1", "b1")[1].strip() == "b1 | b1 梗概"
    assert launch(d, "synopsis", "b24")[0] == 2


def test_translator_asks_user_and_applies_answer(loop):
    from conftest import launch_process
    d, project = loop["p1"], loop["project"]
    project("loop", "channel", "demo", "p1")
    assert launch(d, "ask", "--block", "b1", "--row", "2:0", "--title", "称呼", "--body", "依据")[0] == 2
    code, result, _ = launch_process(d, "ask", "--block", "b1", "--row", "1:0", "--title", "桥的称呼",
                                     "--body", "这里沿用简称吗？", "--blocking")
    assert code == 0
    assert result.startswith("已提问 #")
    iid = result.strip().removeprefix("已提问 #")
    progress = launch(d, "status")[1]
    assert "packet b2" in progress and "未决问题" in progress
    assert "桥的称呼" in launch(d, "board")[1]
    assert project("board", "reply", "demo", iid, "请给出原句")[0] == 0
    thread = launch(d, "board", iid)[1]
    assert "1:0" in thread and "请给出原句" in thread
    assert launch_process(d, "reply", iid, "原句是「橋を渡る」。")[0] == 0
    item = project("board", "show", "demo", iid)[1]
    assert item["author"] == "p1" and item["thread"][-1]["author"] == "p1"
    assert launch(d, "ack", iid, "agree")[0] == 2
    assert project("board", "edit", "demo", iid, "--rev", str(item["rev"]), "--status", "resolved",
                   "--resolution", "沿用简称“桥”")[0] == 0
    progress = launch(d, "status")[1]
    assert f"board {iid}" in progress and "packet b1" in progress
    packet = launch(d, "packet", "b1")[1]
    assert "沿用简称“桥”" in packet
    reply_file = packet.strip().splitlines()[-1].split(" submit ")[1]
    (d / reply_file).write_text(json.dumps({"rows": rows("b1", GOOD_B1)["rows"]}), encoding="utf-8")
    assert launch_process(d, "submit", reply_file)[0] == 0
    assert launch_process(d, "ack", iid, "applied", "--note", "1:0 已采用简称")[0] == 0
    assert "待核对" not in launch(d, "status")[1]
    assert "p1 applied" in launch(d, "board", iid)[1]


def test_order_checks_and_packet(loop):
    p1, project = loop["p1"], loop["project"]
    project("loop", "channel", "demo", "p1")
    packet = work(p1, "packet")[1]
    assert packet["block"]["id"] == "b1" and [t["target"] for t in packet["glossary"]] == ["桥"]
    assert "还没有向本通道开放" in work(p1, "packet", "b2")[1]
    assert "不在本通道已开放的视野内" in work(p1, "block", "b2")[1]
    code, reply = submit(p1, rows("b1", {"1:0": "过はし"}))
    text = "\n".join(reply["problems"])
    assert code == 1 and "1:1: 缺少译文" in text and "残留" in text
    code, reply = submit(p1, rows("b1", {**GOOD_B1, "1:1": "黑色火车"}))
    assert code == 1 and "定文“列车”" in "\n".join(reply["problems"])
    code, reply = submit(p1, rows("b1", {**GOOD_B1, "1:0": "过河的列车"}))
    assert code == 0 and reply["signals"][0]["row"] == "1:0"  # term not used: a signal, not a blocker
    assert submit(p1, rows("b1", GOOD_B1))[0] == 0
    status = work(p1, "status")[1]
    assert status["tasks"][0]["state"] == "passed" and status["current"] == "b2"
    near = work(p1, "packet", "b2")[1]["near"][0]
    assert near["block"] == "b1" and near["rows"][0]["own_translation"] == "过桥的列车"


def test_existing_plan_stops_work_until_source_visibility_is_fixed(loop):
    from conftest import edit_source
    from emt.database import Store

    project, directory = loop["project"], loop["p1"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert submit(directory, rows("b1", GOOD_B1))[0] == 0
    code, task = work(directory, "dispatch", "b2")
    assert code == 0, task
    (directory / task["reply_file"]).write_text(json.dumps({"rows": [{"id": "2:0", "target": "桥"}]}), encoding="utf-8")

    db = project.layout.db("demo")
    with Store(db) as store:
        b1, b2 = store.block("b1"), store.block("b2")
    edit_source(db, [{"kind": "block", "op": "replace", "id": "b1", "data": {**b1, "visible": ["b2"]}}])
    code, check, _ = project("loop", "check", "demo")
    assert code == 1 and check["problems"][0] == "b1 的 visible 引用了 b2，须引用同一故事线中更早的有效块"

    edit_source(db, [
        {"kind": "block", "op": "add", "id": "b0", "data": {"id": "b0", "order": 0, "chapter": "c1", "visible": []}},
        {"op": "add", "id": "0:0", "block": "b0", "data": {"id": "0:0", "type": "text", "speaker_id": None, "text": "序"}},
        {"kind": "block", "op": "replace", "id": "b1", "data": {**b1, "visible": ["b0"]}},
    ])
    problem = "b2 的 visible 缺少 b1 的前置块 b0"
    code, view = work(directory, "status")
    assert code == 0 and view["admission_problems"] == [problem] and view["current"] is None
    code, result = work(directory, "dispatch", "b2")
    assert code == 2 and problem in result
    code, result = work(directory, "submit", task["reply_file"])
    assert code == 2 and problem in result
    code, out, _ = launch(directory, "status")
    assert code == 0 and "翻译准入待处理" in out and "packet" not in out

    edit_source(db, [{"kind": "block", "op": "replace", "id": "b2", "data": {**b2, "visible": ["b0", "b1"]}}])
    code, b1_packet = work(directory, "packet", "b1")
    assert code == 0 and {r["id"]: r["own_translation"] for r in b1_packet["source"]} == GOOD_B1
    assert submit(directory, rows("b1", GOOD_B1))[0] == 0
    code, task = work(directory, "dispatch", "b2")
    assert code == 0, task


def test_default_packet_uses_block_rows(loop):
    channel = loop["p1"]
    loop["project"]("loop", "channel", "demo", "p1")
    code, block, _ = work_raw(channel, "block", "b1")
    assert code == 0
    block_rows = block.partition("\n")[2].rstrip("\n")
    assert "1:1 | text | 003 | 无名牌 | 黒い列車\n    二行目" in block_rows
    data = work(channel, "packet")[1]
    assert all("source_signature" not in r and "input_signature" not in r for r in data["source"])
    for args in (("packet",), ("packet", "--section", "source")):
        code, text, _ = work_raw(channel, *args)
        assert code == 0 and block_rows in text
        assert "signature" not in text
    assert submit(channel, rows("b1", GOOD_B1))[0] == 0
    for cmd in ("packet", "context"):
        code, text, _ = work_raw(channel, cmd, "b2")
        assert code == 0 and "## b1\n1:0 | text | 001 | ミナ | 橋を渡る\n    [本通道] 过桥的列车" in text


def test_packet_limits_history_but_keeps_current_source_and_exact_dependencies(loop):
    from conftest import edit_row, edit_source, launch_process
    from emt.consistency.inputs import NEAR_ROWS, NEAR_CHARS

    d, project = loop["p1"], loop["project"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert project("loop", "remove-blocks", "demo", "--block", "b1")[0] == 0
    history = [f"1:{i}" for i in range(2, NEAR_ROWS + 5)]
    edit_source(project.db(), [{"op": "add", "block": "b1", "id": rid,
                                "data": {"id": rid, "type": "dialogue", "speaker_id": "001", "text": f"前文{rid}。"}}
                               for rid in history])
    long_source = "今" * (NEAR_CHARS + 100)
    edit_row(project.db(), "2:0", text=long_source)
    packet = work(d, "packet")[1]
    assert packet["near"][0]["partial"]
    assert [r["id"] for r in packet["near"][0]["rows"]] == history[-NEAR_ROWS:]
    assert packet["synopsis"] == [{"block": "b1", "summary": "b1 梗概"}]
    code, text, err = launch_process(d, "packet")
    assert code == 0, err
    assert long_source in text and text.count("前文1:") == NEAR_ROWS
    assert len(text) - len(long_source) < 1800  # metadata, 32 short rows, summary and reply instructions
    assert "全文用 block b1" in text and "前文1:2。" not in text
    assert "前文1:2。" in launch(d, "block", "b1")[1]
    path = text.strip().split(" submit ")[-1]
    (d / path).write_text(json.dumps({"rows": [{"id": "2:0", "target": "现在"}]}), encoding="utf-8")
    edit_row(project.db(), history[0], text="在窗口之外")
    assert launch(d, "submit", path)[0] == 0
    assert work(d, "status")[1]["tasks"][0]["state"] == "passed"
    edit_row(project.db(), history[1], text="仍在窗口之外")
    assert work(d, "status")[1]["tasks"][0]["state"] == "passed"
    edit_row(project.db(), history[-1], text="变更\n" + "字" * (NEAR_CHARS - 3))
    assert work(d, "status")[1]["tasks"][0]["stale"] == ["2:0"]
    assert launch(d, "submit", path)[0] == 2
    near = work(d, "packet", "b2")[1]["near"]
    assert len(near[0]["rows"]) == 1 and len(near[0]["rows"][0]["text"]) == NEAR_CHARS
    edit_row(project.db(), history[-1], text="字" * (NEAR_CHARS + 1))
    packet = work(d, "packet", "b2")[1]
    assert not packet["near"] and packet["synopsis"][0]["block"] == "b1"


def test_dispatch_keeps_versions_out_of_translator_round_trip(loop):
    channel, project, coordinator = loop["p1"], loop["project"], loop["u"]
    project("loop", "channel", "demo", "p1")
    old = work(channel, "dispatch")[1]
    assert launch(channel, "packet")[1].startswith(old["packet"] + "\n")
    assert "橋 | 桥" in old["packet"]
    assert all(k not in old["packet"] for k in ("signature", "# world", "# board", old["reply_file"]))
    put(coordinator, "world:train", {"title": "列车", "body": "这一幕在车上。",
        "visibility": {"spoiler_free": True}})
    put(coordinator, "world:late", {"title": "后文", "body": "第二块才揭示", "visibility": {"reveal_after": "b2"}})
    assert [w["name"] for w in work(channel, "world", "--at", "b1")[1]["world"]] == ["train"]
    assert work(channel, "dispatch")[1]["packet"] == old["packet"]
    assert "world --at b1" in old["packet"]
    iid = work(channel, "ask", "--block", "b1", "--title", "称呼", "--body", "待定")[1]["id"]
    assert "# board" not in work(channel, "dispatch")[1]["packet"]
    rev = project("board", "show", "demo", str(iid))[1]["rev"]
    project("board", "edit", "demo", str(iid), "--rev", str(rev), "--status", "resolved", "--resolution", "保留称呼")
    new = work(channel, "dispatch")[1]
    assert "这一幕在车上。" not in new["packet"] and "称呼 | 保留称呼" in new["packet"]
    assert old["reply_file"] != new["reply_file"]
    for task in (old, new):
        (channel / task["reply_file"]).write_text(json.dumps({"rows": rows("b1", GOOD_B1)["rows"]}), encoding="utf-8")
    code, result = work(channel, "submit", old["reply_file"])
    assert code == 2 and result["redispatch"] == "b1"
    assert work(channel, "status")[1]["tasks"][0]["missing"] == 2
    assert work(channel, "submit", new["reply_file"])[1]["changed"] == 2
    assert work(channel, "submit", new["reply_file"])[1]["changed"] == 0


def test_world_is_lookup_only(loop):
    from emt.database import Store
    channel, project, coordinator = loop["p1"], loop["project"], loop["u"]
    project("loop", "channel", "demo", "p1")
    task = work(channel, "dispatch")[1]
    world = {"title": "设定", "body": "按剧情视野查阅的正文", "visibility": {"spoiler_free": True}}
    (coordinator / "e.json").write_text(json.dumps({"key": "world:w", "data": {**world, "applies_to": {"global": True}}}),
                                        encoding="utf-8")
    code, result = run(coordinator, "put", "e.json")
    assert code == 1 and "applies_to" in str(result["problems"])
    with Store(project.db()) as store:
        store.put_knowledge("world:w", None, world)
    assert work(channel, "dispatch")[1]["packet"] == task["packet"]
    assert "world" not in work(channel, "packet")[1]
    assert work(channel, "world", "--at", "b1")[1]["world"] == [{"name": "w", **world}]
    (channel / task["reply_file"]).write_text(json.dumps({"rows": rows("b1", GOOD_B1)["rows"]}), encoding="utf-8")
    assert work(channel, "submit", task["reply_file"])[0] == 0


def test_board_convergence_and_staleness(loop, tmp_path):
    p1, project, u = loop["p1"], loop["project"], loop["u"]
    project("loop", "channel", "demo", "p1")
    submit(p1, rows("b1", GOOD_B1))
    code, reply = work(p1, "ask", "--block", "b2", "--title", "三つ?", "--body", "数字", "--row", "2:0", "--blocking")
    iid = reply["id"]
    status = work(p1, "status")[1]
    assert status["tasks"][1]["state"] == "blocked" and status["current"] is None
    problems = project("loop", "check", "demo")[1]["problems"]
    assert any("仍未决" in p for p in problems) and any("p1 b2" in p for p in problems)
    item = project("board", "show", "demo", str(iid))[1]
    assert project("board", "edit", "demo", str(iid), "--rev", "9", "--status", "resolved", "--resolution", "x")[0] == 2
    assert project("board", "edit", "demo", str(iid), "--rev", str(item["rev"]), "--status", "resolved",
                   "--resolution", "三座桥")[0] == 0
    assert submit(p1, rows("b2", {"2:0": "三座桥"}))[0] == 0
    problems = project("loop", "check", "demo")[1]["problems"]
    assert any("共识去向未落实" in p for p in problems) and any("尚未对当前内容表态" in p for p in problems)
    assert work(p1, "ack", str(iid), "object")[0] == 2  # object needs a reason
    assert work(p1, "ack", str(iid), "applied", "--note", "2:0 改为三座桥")[0] == 0
    assert project("board", "propose", "demo", str(iid), "--target", "local", "--proposal", "仅本处")[0] == 0
    assert project("loop", "check", "demo")[0] == 0

    # A new knowledge version changes the term: rows containing it become stale until re-checked.
    put(u, "term:橋", {"source": "橋", "target": "桥梁"})
    assert project("knowledge", "check", "demo")[0] == 0
    status = work(p1, "status")[1]
    assert status["tasks"][0]["stale"] == ["1:0"] and status["tasks"][1]["stale"] == ["2:0"]
    assert project("loop", "check", "demo")[0] == 1
    assert submit(p1, rows("b1", {**GOOD_B1, "1:0": "过桥梁的列车"}, "v2"))[0] == 0
    assert submit(p1, rows("b2", {"2:0": "三座桥梁"}, "v2"))[0] == 0
    assert project("loop", "check", "demo")[0] == 0


def test_tags_skip_blocks(loop, tmp_path):
    from conftest import launch_process

    p1, project = loop["p1"], loop["project"]
    spec = tmp_path / "tag.json"
    spec.write_text(json.dumps({"label": "方言", "kind": "content"}), encoding="utf-8")
    assert project("tags", "define", "demo", "dialect", "--input", spec)[0] == 0
    assert project("tags", "set", "demo", "b1", "--tag", "dialect")[0] == 0
    project("loop", "channel", "demo", "p1")
    status = work(p1, "status")[1]
    assert status["tasks"][0]["state"] == "skipped" and status["current"] == "b2"
    code, text, err = launch_process(p1, "block", "b1")
    assert code == 2 and not text and "不在本通道已开放的视野内" in err
    assert work(p1, "packet", "b1")[0] == 2
    hit = work(p1, "search", "橋", "--at", "b2")[1]["hits"]
    assert [row["id"] for row in hit] == ["2:0"]
    put(loop["u"], "world:at-b1", {"title": "前情", "body": "前情详情", "visibility": {"reveal_after": "b1"}})
    packet = work(p1, "packet", "b2")[1]
    assert packet["near"] == [] and packet["synopsis"] == []
    assert launch(p1, "world", "--at", "b2")[1].strip() == "（本块没有可查阅的设定）"
    assert work(p1, "ask", "--block", "b2", "--row", "1:0", "--title", "依据", "--body", "前文")[0] == 2
    assert submit(p1, rows("b2", {"2:0": "三座桥"}))[0] == 0
    problems = project("loop", "check", "demo")[1]["problems"]
    assert "b1: 没有通道接这一块" in problems
    assert project("loop", "channel", "demo", "p1", "--allow", "dialect")[0] == 0
    status = work(p1, "status")[1]
    assert status["current"] == "b1" and status["tasks"][1]["state"] == "stale"
    code, text, _ = launch_process(p1, "block", "b1")
    assert code == 0 and "1:0" in text
    assert submit(p1, rows("b1", GOOD_B1))[0] == 0
    assert work(p1, "packet", "b2")[1]["near"][0]["block"] == "b1"
    assert "前情详情" in launch(p1, "world", "--at", "b2")[1]
