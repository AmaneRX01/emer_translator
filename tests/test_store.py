import pytest

from emt.errors import Conflict, ToolError
from emt.validation.source import Source
from emt.database import Store


@pytest.fixture
def store(tmp_path, source_dir):
    s = Store(tmp_path / "p.db", create=True)
    s.init_meta({"name": "p"})
    s.replace_source(Source(source_dir))
    s.register_harness("h", "read", tmp_path / "h", ["claude"])
    yield s
    s.close()


def test_source_tables(store):
    assert [b["id"] for b in store.blocks()] == ["b1", "b2"]
    assert store.block("b1")["row_count"] == 2
    assert [r["id"] for r in store.rows("b1")] == ["1:0", "1:1"]
    assert [r["id"] for r in store.search("橋")] == ["1:0", "2:0"]
    assert store.row_blocks(["1:1", "nope"]) == {"1:1": "b1"}
    assert store.source_imported()


def test_submit_versions_and_latest(store):
    assert store.submit("h", "read", "reading", "b1", {"v": 1}) == 1
    assert store.submit("h", "read", "reading", "b1", {"v": 2}) == 2
    latest = store.artifacts("h")
    assert len(latest) == 1 and latest[0]["content"] == {"v": 2}
    assert store.artifact("h", "reading", "b1", version=1)["content"] == {"v": 1}


def test_every_write_advances_change_seq(store):
    before = store.latest_seq()
    store.submit("h", "read", "reading", "b1", {})
    assert store.latest_seq() == before + 1
    assert store.conn.execute("SELECT action FROM event WHERE seq > ?", (before,)).fetchone()[0] == "artifact.submit"


def test_review_optimistic_concurrency(store):
    store.submit("h", "read", "reading", "b1", {})
    first = store.save_review("h", "reading", "b1", "reviewed", "ok", 0)
    assert first["rev"] == 1
    with pytest.raises(Conflict):
        store.save_review("h", "reading", "b1", "question", "stale", 0)
    assert store.save_review("h", "reading", "b1", "question", "?", 1)["rev"] == 2


def test_readonly_connection_refuses_writes(store):
    ro = Store(store.path, readonly=True)
    try:
        with pytest.raises(ToolError):
            ro.submit("h", "read", "reading", "b1", {})
        assert ro.blocks()
    finally:
        ro.close()


def test_harness_with_submissions_cannot_be_removed(store):
    store.submit("h", "read", "reading", "b1", {})
    with pytest.raises(ToolError):
        store.remove_harness("h")


def test_failed_write_rolls_back(store):
    seq = store.latest_seq()
    with pytest.raises(ToolError):
        store.register_harness("h", "read", "elsewhere", [])
    assert store.latest_seq() == seq


def test_source_validation(source_dir):
    (source_dir / "rows" / "b2.jsonl").write_text(
        '{"id": "1:0", "type": "bogus", "speaker_id": "777", "text": 1}\n', encoding="utf-8")
    with pytest.raises(ToolError) as info:
        Source(source_dir)
    text = str(info.value)
    assert "重复" in text and "type 无效" in text and "speaker_id" in text and "text 必须" in text


def test_projects_keep_identical_row_and_knowledge_keys_in_separate_databases(tmp_path, source_dir):
    from emt.paths import Layout
    from emt.database import translations
    from test_consistency import submit

    layout = Layout(tmp_path)
    with Store(layout.db("first"), create=True) as first, Store(layout.db("second"), create=True) as second:
        for name, store in (("first", first), ("second", second)):
            store.init_meta({"name": name, "target_language": "zh-Hans"})
            store.replace_source(Source(source_dir))
        assert first.path != second.path
        first.put_knowledge("world:person", None, {"body": "项目甲的设定"})
        second.put_knowledge("world:person", None, {"body": "项目乙的设定"})
        submit(first, body="甲的译文")
        submit(second, body="乙的译文")
        second_seq = second.latest_seq()
        submit(first, body="甲的修订")
        assert first.knowledge_item("world:person")["data"]["body"] == "项目甲的设定"
        assert second.knowledge_item("world:person")["data"]["body"] == "项目乙的设定"
        assert len(translations.history(first, "1:0")) == 2
        assert translations.get(second, "1:0")["current"]["body"] == "乙的译文"
        assert len(translations.history(second, "1:0")) == 1
        assert second.latest_seq() == second_seq
    with Store(layout.db("second"), readonly=True) as reopened:
        assert reopened.knowledge_item("world:person")["data"]["body"] == "项目乙的设定"


def test_harness_named_by_records_or_plans_cannot_be_removed(tmp_path, source_dir):
    from emt.database import records
    with Store(tmp_path / "data" / "project.db", create=True) as s:
        s.init_meta({"name": "p"})
        s.replace_source(Source(source_dir))
        for hid in ("t", "q", "p", "f", "free"):
            s.register_harness(hid, "translate", tmp_path / hid, ["claude"])
        s.register_harness("next", "rules", tmp_path / "next", ["claude"], {"from": "f"})
        with s.tx("test", "text.put", "1:0") as c:
            c.execute("INSERT INTO text(row,track,body,stage,harness,created_at,language) VALUES (?,?,?,?,?,?,?)",
                      ("1:0", "channel:t", "过桥", "translate", "t", "now", "zh-Hans"))
        records.board_add(s, "translate", "block:b1", "question", "题", "问", "q", False)
        s.put_config("rewrite:compose", {"channels": [{"id": "c", "sources": ["p"], "rewrite": "x", "normalize": "y"}]})
        for hid, use in (("t", "译文"), ("q", "讨论"), ("p", "config/rewrite/compose.json"), ("f", "next 的 --from")):
            with pytest.raises(ToolError, match=use):
                s.remove_harness(hid)
        s.remove_harness("free")
        assert {h["id"] for h in s.harnesses()} == {"t", "q", "p", "f", "next"}


def test_harness_list_shows_roles(project):
    assert project("harness", "create", "demo", "adapt", "--role", "normalize", "--id", "n")[0] == 0
    assert [(h["id"], h["role"]) for h in project("harness", "list", "demo")[1]] == [("n", "normalize")]
