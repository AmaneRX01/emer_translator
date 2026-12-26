import json

import pytest

from conftest import call, edit_source, launch, write_jsonl

BASE = ("harnesses", "demo")


def path(project, folder, hid):
    return project.root.joinpath(*BASE, folder, f"harness-{hid}")


@pytest.fixture
def rules(project):
    assert project("harness", "create", "demo", "reading", "--id", "r")[0] == 0
    code, _, err = project("harness", "create", "demo", "rules", "--id", "c", "--from", "r")
    assert code == 0, err
    return path(project, "stage-3-rules", "c")


def submit(d, kind, content):
    (d / "x.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return call(d, "submit", kind, "x.json")


def problems(d, kind, content):
    code, reply = submit(d, kind, content)
    assert code == 1, reply
    return "\n".join(reply["problems"])


def ev(*names):
    return {"searches": list(names), "review": "逐处核对"}


def repetition(**overrides):
    rule = {"id": "r1", "status": "proposed", "scope": "全作", "note": "桥的回声", "refs": ["1:0"],
            "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "橋"}], "evidence": ev("bridge")}
    rule.update(overrides)
    return {"topic": "rep", "title": "复现", "type": "exact_repetition", "rules": [rule]}


def test_from_is_required_and_checked(project):
    assert project("harness", "create", "demo", "reading", "--id", "r")[0] == 0
    assert project("harness", "create", "demo", "inspection", "--id", "i")[0] == 0
    code, _, err = project("harness", "create", "demo", "rules", "--id", "c")
    assert code == 2 and "--from" in err
    assert project("harness", "create", "demo", "rules", "--id", "c", "--from", "i")[0] == 2
    assert project("harness", "create", "demo", "reading", "--id", "x", "--from", "r")[0] == 2


def test_reads_origin_reading(project, rules):
    reader = path(project, "stage-2-reading", "r")
    (reader / "r.json").write_text(json.dumps({"block": "b1", "summary": "过桥", "refs": ["1:0"], "findings": []}),
                                   encoding="utf-8")
    assert launch(reader, "submit", "reading", "r.json")[0] == 0
    (reader / "w.json").write_text(json.dumps({"topic": "t", "title": "人物", "entries": [
        {"status": "observed", "note": "ミナ", "refs": ["1:0"]}]}), encoding="utf-8")
    assert launch(reader, "submit", "world", "w.json")[0] == 0
    assert call(rules, "summaries")[1]["summaries"][0]["summary"] == "过桥"
    assert "- [observed] ミナ（1:0）" in launch(rules, "my-world")[1]


def test_search_save(rules):
    code, out, _ = launch(rules, "search", "橋", "--save", "bridge")
    assert code == 0 and "已保存为搜索证据 bridge" in out and "| 001 | ミナ |" in out
    assert call(rules, "evidence")[1]["evidence"][0]["total"] == 2
    assert "没有命中" in launch(rules, "search", "存在しない", "--save", "none")[2]
    assert "空串" in launch(rules, "search", "a?", "--regex", "--save", "bad")[2]
    hits = call(rules, "search", "^三", "--regex")[1]["hits"]
    assert [h["id"] for h in hits] == ["2:0"]
    assert [h["id"] for h in call(rules, "search", "橋", "--speaker", "001")[1]["hits"]] == ["1:0"]
    assert "下一页" not in launch(rules, "search", "橋", "--limit", "2")[1]
    assert "下一页：--page 2 --limit 1" in launch(rules, "search", "橋", "--limit", "1")[1]
    second = launch(rules, "search", "橋", "--regex", "--limit", "1", "--page", "2")[1]
    assert "2:0" in second and "1:0" not in second and "下一页" not in second
    assert "下一页" not in launch(rules, "search", "橋", "--speaker", "001", "--limit", "1")[1]
    assert launch(rules, "search", "橋", "--page", "2", "--save", "page")[0] == 2
    assert len(call(rules, "search", "橋", "--save", "whole", "--limit", 1)[1]["hits"]) == 2


def test_search_and_evidence_ignore_adapted_edition_blocks(project, rules):
    launch(rules, "search", "橋", "--save", "bridge")
    edit_source(project.db(), [
        {"kind": "block", "op": "add", "id": "b1.kids", "data": {"id": "b1.kids", "order": 900, "chapter": "c1", "title": None,
                                                                "visible": [], "edition": "kids", "derived_from": ["b1"]}},
        {"op": "add", "id": "k:0", "block": "b1.kids", "data": {"id": "k:0", "type": "text", "speaker_id": None, "text": "橋"}}])
    assert [h["id"] for h in call(rules, "search", "橋")[1]["hits"]] == ["1:0", "2:0"]
    assert launch(rules, "block", "b1.kids")[0] != 0
    assert submit(rules, "consistency", repetition())[0] == 0


def test_consistency_rules(rules):
    launch(rules, "search", "橋", "--save", "bridge")
    launch(rules, "search", "三つ", "--save", "three")
    assert submit(rules, "consistency", repetition())[0] == 0
    assert "未被所引搜索证据覆盖: 1:0" in problems(rules, "consistency", repetition(evidence=ev("three")))
    assert "没有名为 'nope'" in problems(rules, "consistency", repetition(evidence=ev("nope")))
    assert "只有 confirmed" in problems(rules, "consistency", repetition(target={"status": "binding", "text": "桥"}))
    same_row = repetition(members=[{"id": "1:0", "quote": "橋"}, {"id": "1:0", "quote": "渡る"}])
    assert "至少 2 个不同原文行" in problems(rules, "consistency", same_row)
    protect = {**repetition(), "type": "difference_protection"}
    assert "至少有 2 种不同写法" in problems(rules, "consistency", protect)
    reveal = {"topic": "rev", "title": "揭示", "type": "information_reveal", "rules": [
        {"id": "v1", "status": "unresolved", "scope": "s", "note": "n", "refs": ["2:0"], "evidence": ev("bridge"),
         "reveal": {"routes": [], "characters": ["ミナ"], "after": "zz", "condition": "c"}}]}
    assert "reveal.after" in problems(rules, "consistency", reveal)
    empty = {"topic": "concept", "title": "概念", "type": "concept_consistency", "rules": [],
             "empty_reason": "未发现", "evidence": ev("bridge")}
    assert submit(rules, "consistency", empty)[0] == 0


def test_style_and_status(rules, project, tmp_path):
    launch(rules, "search", "橋", "--save", "bridge")
    translation = {"topic": "overall", "title": "整体", "kind": "translation", "subject": "全作", "entries": [
        {"id": "s1", "status": "confirmed", "scope": "全作", "note": "敬体", "refs": [],
         "basis": [{"doc": "style.md", "quote": "敬体で訳す"}]}]}
    assert submit(rules, "style", translation)[0] == 0
    bad_basis = {**translation, "entries": [{**translation["entries"][0], "basis": [{"doc": "style.md", "quote": ""}]}]}
    assert "quote 必须是非空字符串" in problems(rules, "style", bad_basis)
    status = call(rules, "status")[1]
    assert not status["complete"] and "translation 风格至少要有一条带原文 refs 的条目" in status["missing"]
    grounded = {**translation, "entries": translation["entries"] + [
        {"id": "s2", "status": "proposed", "scope": "叙述", "note": "短句", "refs": ["1:0"], "evidence": ev("bridge")}]}
    assert submit(rules, "style", grounded)[0] == 0
    voice = {"topic": "mina", "title": "ミナ", "kind": "voice", "subject": "001", "entries": [
        {"id": "s1", "status": "proposed", "scope": "s", "note": "n", "refs": ["1:0"], "evidence": ev("bridge")}]}
    assert "id s1 已用于 style/overall" in problems(rules, "style", voice)
    voice["entries"][0]["id"] = "v1"
    assert "refs 必须是非空" in problems(rules, "style", {**voice, "entries": [{**voice["entries"][0], "refs": []}]})
    assert submit(rules, "style", voice)[0] == 0
    assert submit(rules, "consistency", repetition())[0] == 0
    for t in ("concept_consistency", "difference_protection", "information_reveal"):
        assert submit(rules, "consistency", {"topic": t, "title": t, "type": t, "rules": [],
                                             "empty_reason": "未发现", "evidence": ev("bridge")})[0] == 0
    assert call(rules, "status")[1]["complete"]


def test_evidence_replays_against_current_source(rules, project, source_dir):
    launch(rules, "search", "橋", "--save", "bridge")
    write_jsonl(source_dir / "rows" / "b2.jsonl", [
        {"id": "2:0", "type": "text", "speaker_id": None, "text": "三つの橋", "translatable": True},
        {"id": "2:1", "type": "text", "speaker_id": None, "text": "また橋", "translatable": True},
    ])
    assert project("source", "import", "demo", source_dir)[0] == 0
    assert "原文已变化" in problems(rules, "consistency", repetition())
