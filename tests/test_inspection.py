import json

import pytest

from conftest import call, launch, write_jsonl


def make(project, source_dir=None):
    code, _, err = project("harness", "create", "demo", "inspection", "--id", "s")
    assert code == 0, err
    return project.root / "harnesses" / "demo" / "stage-1-inspection" / "harness-s"


def test_launcher_and_read_only_commands(project):
    d = make(project)
    assert (d / "inspect.py").is_file() and not (d / "read.py").exists()
    assert "report.md" in (d / "AGENTS.md").read_text(encoding="utf-8")
    assert launch(d, "info")[0] == 2
    code, _, err = launch(d, "submit", "reading", "x.json")
    assert code == 2 and "invalid choice" in err


def test_stats_and_speakers(project):
    d = make(project)
    stats = call(d, "stats")[1]
    assert stats["blocks"] == 2 and stats["rows"] == 3 and stats["rows_without_speaker"] == 1
    assert stats["row_types"] == {"text": 3}
    speakers = call(d, "speakers")[1]
    by_id = {s["id"]: s for s in speakers["speakers"]}
    assert by_id["001"]["rows"] == 1 and by_id["001"]["first_block"] == "b1"
    assert "（空白名牌）" in launch(d, "speakers")[1]


def test_choices_and_graph(emt, source_dir):
    write_jsonl(source_dir / "choices.jsonl", [
        {"id": "c1", "block": "b1", "prompt": "1:0", "options": [{"row": "1:1", "text": "行く", "target": "b2"}]}])
    (source_dir / "graph.json").write_text(json.dumps({"edges": [{"from": "b1", "to": "b2", "via": "choice"}]}),
                                           encoding="utf-8")
    assert emt("project", "init", "demo")[0] == 0 and emt("source", "import", "demo", source_dir)[0] == 0
    d = make(emt)
    assert call(d, "choices", "--block", "b2")[1]["choices"][0]["id"] == "c1"
    assert "1:1 → b2 | 行く" in launch(d, "choices")[1]
    graph = call(d, "graph")[1]
    assert graph["edges"] and graph["isolated_blocks"] == []


def test_graph_reports_isolated_blocks(project):
    d = make(project)
    assert call(d, "graph")[1]["isolated_blocks"] == ["b1", "b2"]


def test_search_caps_output_and_only_promises_real_pages(project):
    from conftest import edit_source
    d = make(project)
    edit_source(project.db(), [{"op": "add", "id": f"m{i}", "block": "b1",
                                "data": {"id": f"m{i}", "text": f"命中{i}", "speaker_id": None, "type": "text"}}
                               for i in range(21)])
    first = launch(d, "search", "命中")[1]
    assert first.count("命中") == 20 and first.endswith("下一页：--page 2\n")
    second = launch(d, "search", "命中", "--page", "2")[1]
    assert second.count("命中") == 1 and "命中20" in second and "下一页" not in second
    assert not call(d, "search", "命中", "--limit", "21")[1]["truncated"]
    for param in ("--limit", "--page"):
        assert launch(d, "search", "命中", param, "0")[0] == 2


@pytest.fixture
def edition_source(source_dir):
    """b1.kids is an adapted edition block of b1 (stage 8 output), imported with the original work."""
    blocks = [json.loads(line) for line in (source_dir / "blocks.jsonl").read_text(encoding="utf-8").splitlines()]
    write_jsonl(source_dir / "blocks.jsonl", blocks + [
        {"id": "b1.kids", "order": 3, "chapter": "c1", "title": None, "visible": [], "edition": "kids", "derived_from": ["b1"]}])
    write_jsonl(source_dir / "rows" / "b1.kids.jsonl", [
        {"id": "k:0", "type": "text", "speaker_id": None, "text": "はしをわたる", "translatable": True}])
    return source_dir


def test_edition_blocks_are_not_inspected(emt, edition_source):
    assert emt("project", "init", "demo")[0] == 0
    code, _, err = emt("source", "import", "demo", edition_source)
    assert code == 0, err
    d = make(emt)
    assert call(d, "graph")[1]["isolated_blocks"] == ["b1", "b2"]
    assert [b["id"] for b in call(d, "blocks")[1]["blocks"]] == ["b1", "b2"]
    stats = call(d, "stats")[1]
    assert stats["blocks"] == 2 and stats["rows"] == 3 and stats["rows_without_speaker"] == 1
    assert sum(s["rows"] for s in call(d, "speakers")[1]["speakers"]) == 2
