import json

import pytest

from conftest import call, launch


@pytest.fixture
def reader(project):
    code, _, err = project("harness", "create", "demo", "reading", "--id", "r")
    assert code == 0, err
    return project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-r"


def submit(d, kind, content):
    (d / "x.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    code, out, err = launch(d, "submit", kind, "x.json")
    return code, out or err


def problems(d, kind, content):
    code, reply = submit(d, kind, content)
    assert code == 1 and reply.startswith("未入库 ")
    return reply


def test_reading_horizon_and_findings(reader):
    # b2 sees b1, so refs into b1 are fine; b1 does not see b2.
    ok = {"block": "b2", "summary": "三つの橋", "refs": ["2:0", "1:0"],
          "findings": [{"kind": "foreshadowing", "status": "inferred", "note": "桥", "refs": ["1:0"], "quote": "橋"}]}
    assert submit(reader, "reading", ok)[0] == 0
    text = problems(reader, "reading", {"block": "b1", "summary": "  ", "refs": ["2:0"], "findings": [
        {"kind": "mood", "status": "sure", "note": "", "refs": ["1:1"], "quote": "不在"}]})
    for expected in ("summary 必须是非空", "超出本块视野: 2:0", "至少要有一条属于本块", "kind 只能是", "status 只能是",
                     "note 必须是非空", "quote 必须是"):
        assert expected in text, expected


def test_summary_counts_non_whitespace(reader):
    content = {"block": "b1", "summary": "字" * 300 + " \n" * 50, "refs": ["1:0"], "findings": []}
    assert submit(reader, "reading", content)[0] == 0
    assert "301 个非空白字符" in problems(reader, "reading", {**content, "summary": "字" * 301})


def test_world(reader):
    good = {"topic": "people", "title": "人物", "entries": [{"status": "observed", "note": "ミナ", "refs": ["2:0"]}]}
    assert submit(reader, "world", good)[0] == 0
    assert "topic 不能为空" in problems(reader, "world", {**good, "topic": "../x"})
    assert "entries 必须是非空数组" in problems(reader, "world", {**good, "entries": []})


def test_context_summaries_status(reader, project):
    code, out, _ = launch(reader, "summaries")
    assert code == 1 and out.strip() == "梗概未齐，缺少：b1 b2"
    empty = "（没有可见的已提交梗概）"
    assert launch(reader, "context", "b2")[1].strip() == empty
    assert project("harness", "create", "demo", "reading", "--id", "other")[0] == 0
    other = reader.parent / "harness-other"
    assert submit(other, "reading", {"block": "b1", "summary": "别人的梗概", "refs": ["1:0"], "findings": []})[0] == 0
    assert launch(reader, "context", "b2")[1].strip() == empty
    assert submit(reader, "reading", {"block": "b1", "summary": "过桥", "refs": ["1:0"], "findings": []})[0] == 0
    assert submit(reader, "reading", {"block": "b2", "summary": "三桥", "refs": ["2:0"], "findings": []})[0] == 0
    assert launch(reader, "context", "b2")[1].strip() == "b1 | 过桥"
    assert launch(reader, "context", "b1")[1].strip() == empty
    code, out, _ = launch(reader, "summaries")
    assert code == 0 and out.splitlines() == ["b1 | c1 | 过桥", "b2 | c1 | 三桥"]
    assert launch(reader, "status")[1].splitlines() == ["梗概 2/2", "world 0 篇", "本阶段尚未完成"]
    assert submit(reader, "world", {"topic": "t", "title": "T", "entries": [
        {"status": "unknown", "note": "n", "refs": ["1:0"]}]})[0] == 0
    assert launch(reader, "status")[1].splitlines()[-1] == "本阶段交付齐全"


def test_bounded_context_can_resume_or_catch_up_without_shared_cursor(reader, project):
    from conftest import edit_source, launch_process
    ids = [f"b{i}" for i in range(1, 13)]
    edit_source(project.db(), [
        {"kind": "block", "op": "add", "id": bid, "data": {"id": bid, "order": i + 1, "visible": ids[:i]}}
        for i, bid in enumerate(ids) if i >= 2
    ] + [
        {"op": "add", "id": f"{i}:0", "block": f"b{i}",
         "data": {"id": f"{i}:0", "type": "text", "speaker_id": None, "text": f"第{i}節"}}
        for i in range(3, 13)
    ])
    for command in ("plan", "status"):
        small = launch(reader, command)[1]
        assert "b1 … b12" in small and "b8" not in small and "--all" in small
        assert "b8" in launch(reader, command, "--all")[1]
    assert launch(reader, "status")[1].count("追加原文") == 1
    for i, bid in enumerate(ids[:-1], 1):
        assert submit(reader, "reading", {"block": bid, "summary": f"回顾{i}", "refs": [f"{i}:0"], "findings": []})[0] == 0
    args = ("context", "b8", "--path", "path-b1")
    code, out, err = launch_process(reader, *args)
    assert code == 0, err
    assert out.count("回顾") == 3 and "b5 | 回顾5" in out and "另有 4 块" in out and "--all" in out
    assert len(out) < 80
    assert launch(reader, *args, "--since", "b5")[1].splitlines() == ["b6 | 回顾6", "b7 | 回顾7"]
    assert launch(reader, *args, "--since", "b7")[1].strip() == "（无新增梗概）"
    assert launch(reader, *args, "--all")[1].count("回顾") == 7
    assert launch(reader, *args)[1] == out
    assert launch(reader, *args, "--all", "--since", "b5")[0] == 2


def test_reading_paths_share_summaries_and_leave_them_available_to_rules(reader, project):
    from conftest import edit_source, launch_process
    from emt.database import Store

    edit_source(project.db(), [
        {"kind": "block", "op": "add", "id": "b3", "data": {"id": "b3", "order": 3, "route": "right", "visible": ["b1"]}},
        {"kind": "block", "op": "add", "id": "b4", "data": {"id": "b4", "order": 4, "route": "join", "visible": ["b1", "b2", "b3"]}},
        {"op": "add", "id": "3:0", "block": "b3", "data": {"id": "3:0", "type": "text", "speaker_id": None, "text": "右の道"}},
        {"op": "add", "id": "4:0", "block": "b4", "data": {"id": "4:0", "type": "text", "speaker_id": None, "text": "合流する"}},
    ])
    code, output, _ = launch_process(reader, "plan")
    assert code == 0 and "path-b4 | 块 b4 | 下一块 b4 | 剩余 1 | 等待前文梗概 b1 b2 b3" in output
    paths = call(reader, "plan")[1]["paths"]
    assert [(p["blocks"], p["waiting_for"]) for p in paths] == [
        (["b1"], []), (["b2"], ["b1"]), (["b3"], ["b1"]), (["b4"], ["b1", "b2", "b3"]),
    ]
    intro, left, right, join = [p["id"] for p in paths]
    assert list(reader.parent.glob("harness-*")) == [reader]
    assert "独立上下文的子 Agent" in (reader / "AGENTS.md").read_text(encoding="utf-8")
    assert "橋を渡る" in launch(reader, "read", "--path", intro)[1]
    assert launch(reader, "read", "--path", left)[0] == 2
    assert launch(reader, "read", "b3", "--path", left)[0] == 2

    def summarize(bid, rid, path, summary):
        name = f"{bid}.json"
        (reader / name).write_text(json.dumps({"block": bid, "summary": summary, "refs": [rid], "findings": []},
                                              ensure_ascii=False), encoding="utf-8")
        return launch(reader, "submit", "reading", name, "--path", path)[0]

    assert summarize("b2", "2:0", left, "走左边。") == 2
    assert summarize("b1", "1:0", intro, "过桥。") == summarize("b1", "1:0", intro, "过桥。") == 0
    assert summarize("b1", "1:0", intro, "重复改稿。") == 2
    with Store(project.db()) as store:
        assert store.artifact("r", "reading", "b1")["version"] == 1
    assert launch(reader, "read", "b1", "--path", intro)[1].splitlines() == ["b1 已读", "过桥。"]
    assert launch(reader, "context", "b2", "--path", left)[1].strip() == "b1 | 过桥。"
    assert "三つの橋" in launch(reader, "read", "--path", left)[1]
    assert summarize("b2", "2:0", left, "走左边。") == 0
    assert launch(reader, "context", "b3", "--path", right)[1].strip() == "b1 | 过桥。"
    assert "右の道" in launch(reader, "read", "--path", right)[1]
    assert launch(reader, "read", "--path", join)[0] == 2
    assert summarize("b3", "3:0", right, "走右边。") == 0
    assert launch(reader, "context", "b3", "--path", right, "--since", "b2")[0] == 2
    assert launch(reader, "context", "b4", "--path", join, "--since", "b3")[1].strip() == "b2 | 走左边。"
    assert launch(reader, "context", "b4", "--path", join)[1].splitlines() == ["b1 | 过桥。", "b2 | 走左边。", "b3 | 走右边。"]
    assert "合流する" in launch(reader, "read", "--path", join)[1]
    assert summarize("b4", "4:0", join, "汇合。") == 0

    assert project("harness", "create", "demo", "rules", "--from", "r", "--id", "rule")[0] == 0
    rules = reader.parent.parent / "stage-3-rules" / "harness-rule"
    assert "汇合。" in launch(rules, "summaries")[1]
    edit_source(project.db(), [{"op": "add", "id": "1:2", "block": "b1",
                                "data": {"id": "1:2", "type": "text", "speaker_id": None, "text": "追記"}}])
    paths = call(reader, "plan")[1]["paths"]
    assert [p["next"] for p in paths] == ["b1", None, None, None]
    assert "追記" in launch(reader, "read", "--path", intro)[1]


def test_meta(reader, project, tmp_path):
    assert "没有基础资料" in launch(reader, "meta")[1]
    doc = project.layout.project("demo") / "meta" / "style.md"
    doc.parent.mkdir()
    doc.write_text("敬体で訳す", encoding="utf-8")  # the file is the document: no import step
    assert "## style.md\n\n敬体で訳す" in launch(reader, "meta")[1]
    assert project("docs", "list", "demo")[1]["meta"] == ["style.md"]
    doc.unlink()
    assert "没有基础资料" in launch(reader, "meta")[1]


def test_edition_blocks_need_no_reading(emt, source_dir):
    from conftest import write_jsonl
    with open(source_dir / "blocks.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"id": "b1.kids", "order": 3, "chapter": "c1", "title": None, "visible": [],
                            "edition": "kids", "derived_from": ["b1"]}) + "\n")
    write_jsonl(source_dir / "rows" / "b1.kids.jsonl", [
        {"id": "k:0", "type": "text", "speaker_id": None, "text": "はしをわたる", "translatable": True}])
    assert emt("project", "init", "demo")[0] == 0 and emt("source", "import", "demo", source_dir)[0] == 0
    assert emt("harness", "create", "demo", "reading", "--id", "r")[0] == 0
    d = emt.root / "harnesses" / "demo" / "stage-2-reading" / "harness-r"
    assert [line.split(" | ")[0] for line in launch(d, "blocks")[1].splitlines()] == ["b1", "b2"]
    assert "改写版本的新块" in problems(d, "reading", {"block": "b1.kids", "summary": "过桥", "refs": ["k:0"], "findings": []})
    for b, r in (("b1", "1:0"), ("b2", "2:0")):
        assert submit(d, "reading", {"block": b, "summary": "梗概", "refs": [r], "findings": []})[0] == 0
    assert launch(d, "summaries")[0] == 0
    assert launch(d, "status")[1].splitlines()[0] == "梗概 2/2"
