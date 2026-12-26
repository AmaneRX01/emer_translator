"""Knowledge revisions written without stated dependencies keep tracking their evidence."""
from emt.commands.review import publish_target
from emt.database import source_delta as sd
from emt.database.dependencies import apply_knowledge, stale
from conftest import source_row

RULE = {"id": "bridge", "type": "exact_repetition", "status": "adopted", "scope": "s", "note": "桥", "refs": ["1:0"],
        "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "橋"}], "sources": [], "visibility": {"spoiler_free": True},
        "target": {"status": "binding", "text": "桥"}}


def evidence(s, key):
    rev = s.knowledge_item(key)["rev"]
    return {(r["kind"], r["key"]) for r in s.conn.execute(
        "SELECT kind,key FROM dependency WHERE owner=? AND revision=?", (f"knowledge:{key}", str(rev)))}, rev


def test_published_target_keeps_the_rules_evidence(store):
    s = store
    s.put_knowledge("world:w", None, {"body": "fact"})
    apply_knowledge(s, "rule:bridge", RULE, "missing",
                    inputs=[{"kind": "source", "key": "1:0"}, {"kind": "knowledge", "key": "world:w"}])
    publish_target(s, None, "bridge", "大桥", None)
    found, rev = evidence(s, "rule:bridge")
    assert rev == 2 and found == {("source", "1:0"), ("source", "2:0"), ("knowledge", "world:w")}
    assert stale(s, "knowledge:rule:bridge", rev) == []
    sd.apply(s, [{"id": "1:0", "op": "replace", "data": {**source_row(s), "text": "changed"}}], sd.version(s))
    assert [d["key"] for d in stale(s, "knowledge:rule:bridge", rev)] == ["1:0"]


def test_plain_put_tracks_cited_rows_and_drops_uncited_ones(store):
    s = store
    s.put_knowledge("world:w", None, {"body": "fact", "refs": ["1:0", "missing-row"]})
    assert evidence(s, "world:w")[0] == {("source", "1:0")}
    s.put_knowledge("world:w", None, {"body": "fact", "refs": ["2:0"]})
    found, rev = evidence(s, "world:w")
    assert found == {("source", "2:0")}
    sd.apply(s, [{"id": "1:0", "op": "replace", "data": {**source_row(s), "text": "changed"}}], sd.version(s))
    assert stale(s, "knowledge:world:w", rev) == []
    s.put_knowledge("world:w", None, {}, deleted=True)
    assert not s.conn.execute("SELECT 1 FROM dependency WHERE owner='knowledge:world:w' AND revision='3'").fetchone()
