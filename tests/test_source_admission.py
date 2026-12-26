import json

import pytest

from conftest import write_jsonl
from emt.validation.source import check


def rows(source_dir, block):
    return source_dir / "rows" / f"{block}.jsonl"


def errors_of(source_dir):
    return check(source_dir)[0]


def test_fixture_passes(source_dir):
    errors, warnings, summary = check(source_dir)
    assert errors == [] and warnings == [] and summary["rows"] == 3


def test_visibility_checks_every_branch_and_rejects_foreign_or_later_ancestors():
    from emt.validation.source import story_visibility_problems
    blocks = [{"id": "root", "visible": []}, {"id": "left", "visible": ["root"]},
              {"id": "right", "visible": ["root"]}, {"id": "tip", "visible": ["right", "root"]},
              {"id": "join", "visible": ["left", "root", "tip", "right"]},
              {"id": "edition", "edition": "a", "visible": []}]
    assert not story_visibility_problems(blocks, {None})
    blocks[4]["visible"].remove("right")
    assert story_visibility_problems(blocks, {None}) == ["join 的 visible 缺少 tip 的前置块 right"]
    blocks[4]["visible"] = ["edition", "join", "root"]
    assert len(story_visibility_problems(blocks, {None})) == 2


@pytest.mark.parametrize("name", ["blocks.jsonl", "speakers.jsonl"])
def test_required_files(source_dir, name):
    (source_dir / name).unlink()
    assert any(name in e for e in errors_of(source_dir))


def test_missing_rows_file_and_bad_block_fields(source_dir):
    write_jsonl(source_dir / "blocks.jsonl", [
        {"id": "b1", "order": 1, "chapter": "c1", "visible": ["b1"]},
        {"id": "b2", "order": 1, "chapter": "zz", "kind": "weird", "visible": ["nope"]},
        {"id": "b3", "order": "3", "chapter": "c1"},
    ])
    text = "\n".join(errors_of(source_dir))
    for expected in ("不能包含自身", "order 1 重复", "kind 只能是", "不存在的块 nope", "zz 不在 chapters",
                     "order 必须是整数", "缺少 rows/b3.jsonl"):
        assert expected in text, expected


def test_row_rules(source_dir):
    write_jsonl(rows(source_dir, "b2"), [
        {"id": "2:0", "type": "text", "text": "x"},
        {"id": "2:1", "type": "text", "speaker_id": None, "text": "y", "translatable": "yes"},
        {"id": "2:2", "type": "text", "speaker_id": None, "text": "z", "continuation_of": "2:3"},
        {"id": "2:3", "type": "text", "speaker_id": None, "text": "w", "continuation_of": "1:0"},
        {"id": "2:4", "type": "text", "speaker_id": None, "text": "v", "continuation_of": "9:9"},
        {"id": "2:5", "type": ["text"], "speaker_id": {"id": "001"}, "text": "u"},
        {"id": "2:6", "type": "mixed", "speaker_id": None, "text": "ab",
         "segments": [{"type": ["narration"], "speaker_id": ["001"], "speaker_name": [], "start": 0, "end": 1},
                      {"type": "narration", "start": 1, "end": 2}]},
    ])
    text = "\n".join(errors_of(source_dir))
    assert "2:5: type 无效" in text and "2:5: speaker_id" in text  # a list or object is reported, not a crash
    assert "type 无效（不能是 mixed）" in text and "speaker_id 不在 speakers.jsonl" in text
    assert "speaker_name 必须是字符串或 null" in text
    assert "显式写 null" in text and "translatable 必须是布尔值" in text
    assert "本块中更早" in text and "不存在的消息 9:9" in text
    assert "2:3" not in text.split("continuation_of")[0] or "1:0 不在" not in text  # b1 is visible from b2


def test_continuation_outside_visible_blocks(source_dir):
    write_jsonl(rows(source_dir, "b1"), [
        {"id": "1:0", "type": "text", "speaker_id": None, "text": "x", "continuation_of": "2:0"},
    ])
    assert any("不在本块或可见前文" in e for e in errors_of(source_dir))


def test_segments(source_dir):
    write_jsonl(rows(source_dir, "b2"), [
        {"id": "2:0", "type": "mixed", "speaker_id": None, "text": "語り。\n《声》",
         "segments": [{"type": "narration", "start": 0, "end": 4}, {"type": "inner_voice", "start": 4, "end": 7}]},
        {"id": "2:1", "type": "mixed", "speaker_id": None, "text": "abc",
         "segments": [{"type": "narration", "start": 0, "end": 1}, {"type": "mixed", "start": 2, "end": 3}]},
        {"id": "2:2", "type": "mixed", "speaker_id": None, "text": "abc"},
        {"id": "2:3", "type": "text", "speaker_id": None, "text": "abc",
         "segments": [{"type": "narration", "start": 0, "end": 3}]},
    ])
    text = "\n".join(errors_of(source_dir))
    assert "2:0" not in text
    assert "无缺口" in text and "必须提供 segments" in text and "只有 mixed" in text


def test_choices_graph_images(source_dir):
    write_jsonl(source_dir / "choices.jsonl", [
        {"id": "c", "block": "b1", "prompt": "2:0", "options": [{"row": "1:1", "target": "nope"}, {"row": "2:0"}]},
    ])
    (source_dir / "graph.json").write_text(json.dumps({"edges": [{"from": "b1", "to": "x", "via": "next"}]}),
                                           encoding="utf-8")
    write_jsonl(source_dir / "images.jsonl", [{"text": "no image"}])
    text = "\n".join(errors_of(source_dir))
    assert "prompt 2:0 不是本块" in text and "target 不是已有剧情块" in text and "选项 2:0 不是本块" in text
    assert "graph.json edges[0]" in text and "images.jsonl 第 1 条" in text


def test_warnings_do_not_block(source_dir, emt):
    (source_dir / "notes.txt").write_text("x", encoding="utf-8")
    (source_dir / "rows" / "orphan.jsonl").write_text("", encoding="utf-8")
    write_jsonl(rows(source_dir, "b2"), [{"id": "2:0", "type": "text", "speaker_id": None, "text": "", "extra": 1}])
    errors, warnings, _ = check(source_dir)
    assert errors == [] and len(warnings) == 4
    assert emt("project", "init", "p")[0] == 0
    code, out, _ = emt("source", "import", "p", source_dir)
    assert code == 0 and len(out["warnings"]) == 4


def test_invalid_utf8_and_json(source_dir):
    rows(source_dir, "b2").write_bytes("{\"id\": \"2:0\"".encode() + b"\n" + "テキスト".encode("cp932") + b"\n")
    text = "\n".join(errors_of(source_dir))
    assert "JSON 无法解析" in text or "UTF-8" in text


def test_import_copies_into_project_and_leaves_origin(source_dir, emt):
    before = {p.relative_to(source_dir): p.read_bytes() for p in source_dir.rglob("*") if p.is_file()}
    assert emt("project", "init", "p")[0] == 0
    code, out, _ = emt("source", "import", "p", source_dir)
    copied = emt.root / "projects" / "p" / "source"
    assert code == 0 and out["copied_to"] == str(copied)
    assert {p.relative_to(copied): p.read_bytes() for p in copied.rglob("*") if p.is_file()} == before
    assert {p.relative_to(source_dir): p.read_bytes() for p in source_dir.rglob("*") if p.is_file()} == before
    assert not (emt.root / "projects" / "p" / "source.incoming").exists()


def test_failed_import_keeps_previous_source(source_dir, emt):
    assert emt("project", "init", "p")[0] == 0
    assert emt("source", "import", "p", source_dir)[0] == 0
    version = emt("project", "status", "p")[1]["meta"]["source_signature"]
    write_jsonl(rows(source_dir, "b2"), [{"id": "1:0", "type": "text", "speaker_id": None, "text": "dup"}])
    code, _, err = emt("source", "import", "p", source_dir)
    assert code == 2 and "重复" in err
    assert emt("project", "status", "p")[1]["meta"]["source_signature"] == version
    assert (emt.root / "projects" / "p" / "source" / "rows" / "b2.jsonl").read_text(encoding="utf-8").count("三つの橋") == 1


def test_check_command_exit_codes(source_dir, emt):
    code, out, _ = emt("source", "check", source_dir)
    assert code == 0 and out["passed"]
    (source_dir / "speakers.jsonl").unlink()
    code, out, _ = emt("source", "check", source_dir)
    assert code == 1 and not out["passed"]


def test_edition_rows_map_only_to_their_originals(source_dir):
    write_jsonl(source_dir / "blocks.jsonl", [
        {"id": "b1", "order": 1, "chapter": "c1", "visible": []},
        {"id": "b2", "order": 2, "chapter": "c1", "visible": ["b1"]},
        {"id": "b1.kids", "order": 3, "chapter": "c1", "visible": [], "edition": "kids", "derived_from": ["b1"]},
    ])
    write_jsonl(rows(source_dir, "b1.kids"), [
        {"id": "e:1", "type": "text", "speaker_id": None, "text": "渡る", "derived_from": ["1:0"]},
        {"id": "e:2", "type": "text", "speaker_id": None, "text": "橋", "derived_from": ["2:0", "nope"]},
    ])
    found = errors_of(source_dir)
    assert len(found) == 2 and all("e:2" in e for e in found) and any("2:0" in e for e in found)
