import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from emt.consistency import status
from emt.consistency.inputs import effective
from emt.documents import guides
from emt.database import Store, translations as tr, source_delta as sd, dependencies
from emt.validation.source import Source
from conftest import source_row
from test_consistency import submit


def test_cached_hashes_match_existing_input_signatures():
    from emt.consistency.hashes import Encoder
    encoder = Encoder()
    value = {"語": ["橋", {"n": 3}], "a": [1, True, None, 1.0, {}, []]}
    expected = "dde2bf2f2bee6b26"
    assert encoder.merkle(value).hex() == expected
    value["語"][1]["n"] = 4
    assert encoder.merkle(value).hex() != expected
    value["語"][1]["n"] = 3
    assert encoder.merkle(dict(reversed(value.items()))).hex() == expected


def computed(monkeypatch):
    """Count verdict computations; the index answers the rest."""
    calls = []
    changed = dependencies._changed
    def count(store, owner, revision, seen):
        calls.append(owner)
        return changed(store, owner, revision, seen)
    monkeypatch.setattr(dependencies, "_changed", count)
    return calls


def consistent(s, row):
    return {r["row"]: r["consistent"] for r in tr.list_rows(s)}[row]


def test_snapshot_readers_use_the_index_and_an_outdated_one_leaves_it(store, monkeypatch):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    calls = computed(monkeypatch)
    with Store(s.path, read_snapshot=True) as reader:
        assert consistent(reader, "1:0") and not calls
    with Store(s.path, read_snapshot=True) as outdated:
        outdated.latest_seq()  # the snapshot starts here
        s.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
        assert not consistent(s, "1:0")
        calls.clear()
        assert consistent(outdated, "1:0") and calls  # computed from its own snapshot, not from the index
    calls.clear()
    assert not consistent(s, "1:0") and not calls


def test_visibility_cache_depends_on_story_structure_and_edition_not_text(store, monkeypatch):
    from emt.validation import source
    from emt.workflows import readers
    from emt.workflows.loop import Loop

    checks = []
    validate = source.story_visibility_problems

    def counted(blocks, editions):
        checks.append(editions)
        return validate(blocks, editions)

    monkeypatch.setattr(source, "story_visibility_problems", counted)
    assert not Loop(store).admission_problems()
    with Store(store.path, read_snapshot=True) as snap:
        assert not readers.plan_paths(snap)[1]
        sd.apply(store, [{"op": "replace", "id": "1:0", "data": {**source_row(store), "text": "新原文"}}], 0)
        assert not Loop(store).admission_problems()
        assert checks == [{None}]
        sd.apply(store, [{"kind": "block", "op": "replace", "id": "b2",
                          "data": {"id": "b2", "order": 2, "visible": []}}], 1)
        problems = Loop(store).admission_problems()
        assert "独立入口" in problems[0] and len(checks) == 2
        assert readers.plan_paths(store)[1] == problems and len(checks) == 2
        assert not status.visibility_problems(store, {"other"}) and len(checks) == 3
        assert not Loop(snap).admission_problems()  # independent of the newer structure in the index
    assert Loop(store).admission_problems() == problems and len(checks) == 4
    monkeypatch.setattr(status, "_open", lambda _: None)
    assert Loop(store).admission_problems() == problems


def test_a_reader_ignores_verdicts_of_writes_passed_after_its_own_pass(store):
    from emt.consistency.inputs import operation
    s = store
    submit(s)
    assert consistent(s, "1:0")
    def read(reader):
        status.sync(reader)  # this operation's pass, before the other session writes
        s.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
        assert not consistent(s, "1:0")  # the other session passes and saves the newer verdict
        return tr.get(reader, "1:0")["consistent"]
    with Store(s.path, read_snapshot=True) as reader:
        assert operation(reader, read, reader)  # its snapshot predates the term


def test_block_speaker_and_chapter_patches_drop_only_affected_verdicts(store, monkeypatch):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    calls = computed(monkeypatch)
    sd.apply(s, [{"kind": "block", "op": "replace", "id": "b2",
                  "data": {"id": "b2", "order": 2, "chapter": "c1", "title": "改", "visible": ["b1"]}},
                 {"kind": "chapter", "op": "replace", "id": "c1",
                  "data": {"id": "c1", "title": "序章", "first_block": "b1"}},
                 {"kind": "speaker", "op": "replace", "id": "003", "data": {"id": "003", "name": "影", "blank": False}}], 0)
    assert consistent(s, "1:0") and not calls  # b1 does not see b2; 1:0 is spoken by 001
    sd.apply(s, [{"kind": "speaker", "op": "replace", "id": "001", "data": {"id": "001", "name": "ミーナ", "blank": False}}], 1)
    assert not consistent(s, "1:0") and "stage:1" in calls


def test_registering_or_removing_a_channel_drops_verdicts(store, monkeypatch):
    # A registered channel reads within the loop's horizon, an unregistered one within the block's visible list.
    s = store
    submit(s)
    assert consistent(s, "1:0")
    calls = computed(monkeypatch)
    loop = {"tasks": [{"id": "b1", "block": "b1"}], "checks": {}, "confirmed": {},
            "channels": {"p1": {"model": "", "allowed_tags": None, "only_tags": None}}}
    s.put_config("loop:translate", loop)
    assert consistent(s, "1:0") and calls
    calls.clear()
    s.put_config("loop:translate", {**loop, "channels": {}})
    assert consistent(s, "1:0") and calls


def test_unrelated_writes_keep_verdicts(store, monkeypatch):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    calls = computed(monkeypatch)
    s.put_knowledge("world:elsewhere", None, {"body": "fact"})
    (s.path.parent.parent / "meta").mkdir(exist_ok=True)
    (s.path.parent.parent / "meta" / "elsewhere.md").write_text("elsewhere", encoding="utf-8")
    guides.put_guide(s, "anything", {"stages": ["translate"]}, "elsewhere")
    sd.apply(s, [{"id": "2:0", "op": "replace", "data": {**source_row(s, "2:0"), "text": "elsewhere"}}], 0)
    assert consistent(s, "1:0") and not calls
    s.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})  # 1:0 reads 橋を渡る
    assert not consistent(s, "1:0") and {c for c in calls if not c.startswith("knowledge:")} == {"stage:1"}


def test_row_patch_never_snapshots_project(store, monkeypatch):
    s = store
    before = sd.token(s)
    monkeypatch.setattr(sd, "_snapshot", lambda *args: pytest.fail("full source snapshot"))
    patch = sd.apply(s, [{"id": "1:0", "op": "replace", "data": {**source_row(s), "text": "changed"}}], 0)
    assert sd.token(s) != before
    sd.revert(s, patch["patches"][0], 1)
    assert sd.token(s) == before
    sd.apply(s, [{"id": "new", "op": "add", "block": "b2", "data": {"id": "new", "speaker_id": None, "type": "text", "text": "new"}}], 2)
    sd.apply(s, [{"id": "new", "op": "exclude"}], 3)


def test_incremental_validation_keeps_incoming_references(store):
    from emt.errors import ToolError
    s = store
    sd.apply(s, [{"id": "2:0", "op": "replace", "data": {**source_row(s, "2:0"), "continuation_of": "1:0"}}], 0)
    with pytest.raises(ToolError, match="continuation_of"):
        sd.apply(s, [{"id": "1:0", "op": "exclude"}], 1)
    assert sd.version(s) == 1


def test_new_tag_scoped_fact_and_tag_changes(store):
    s = store
    guides.put_tag(s, "bridge", {"kind": "content"})
    s.put_knowledge("blocktags:b1", None, {"tags": ["bridge"]})
    submit(s)
    s.put_knowledge("rule:bridge", None, {"note": "fact", "status": "adopted", "applies_to": {"tags": ["bridge"]}, "visibility": {"spoiler_free": True}})
    assert not tr.get(s, "1:0")["consistent"]
    s.put_knowledge("blocktags:b1", None, {"tags": []})
    assert tr.get(s, "1:0")["consistent"]


def test_transitive_evidence_in_explicit_world_dependency(store):
    s = store
    s.put_knowledge("world:fact", None, {"title": "事实", "body": "fact", "visibility": {"spoiler_free": True}},
                    dependencies=[{"kind": "source", "key": "1:0"}])
    submit(s, row="2:0", dependencies=[{"kind": "knowledge", "key": "world:fact", "path": "/body"}])
    assert consistent(s, "2:0")
    sd.apply(s, [{"id": "1:0", "op": "replace", "data": {**source_row(s), "text": "changed"}}], 0)
    assert not tr.get(s, "2:0")["consistent"]


def test_a_record_made_from_an_inconsistent_rule_recovers_with_the_rule(store):
    s = store
    s.put_knowledge("rule:bridge", None, {"note": "fact", "status": "adopted", "applies_to": {"rows": ["1:0"]},
                                          "visibility": {"spoiler_free": True}},
                    dependencies=[{"kind": "source", "key": "2:0"}])
    original = source_row(s, "2:0")
    sd.apply(s, [{"id": "2:0", "op": "replace", "data": {**original, "text": "changed"}}], 0)
    submit(s)  # the rule it reads rests on changed evidence
    assert not consistent(s, "1:0")
    sd.apply(s, [{"id": "2:0", "op": "replace", "data": original}], 1)
    assert consistent(s, "1:0")


def test_new_scope_uses_effective_speaker(store):
    s = store
    s.put_knowledge("speaker_override:one", None, {"row_id": "1:0", "target_speaker_id": "003"})
    submit(s)
    s.put_knowledge("rule:voice", None, {"note": "fact", "status": "adopted", "applies_to": {"speakers": ["003"]}, "visibility": {"spoiler_free": True}})
    assert not tr.get(s, "1:0")["consistent"]


def test_speaker_change_rechecks_block_binding_policy(store):
    s = store
    guides.put_tag(s, "ignore", {"kind": "character", "speakers": ["003"], "binding_policy": "ignore"})
    s.put_knowledge("rule:bridge", None, {"status": "adopted", "members": [{"id": "1:0", "quote": "橋"}],
                                         "target": {"status": "binding", "text": "桥"}, "visibility": {"spoiler_free": True}})
    submit(s)
    assert consistent(s, "1:0")
    sd.apply(s, [{"id": "1:1", "op": "replace", "data": {**source_row(s, "1:1"), "speaker_id": None}}], 0)
    assert not tr.get(s, "1:0")["consistent"]


def test_cross_process_writes_drop_verdicts(store):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    script = """
import json,sys
from emt.database import Store, source_delta as sd
with Store(sys.argv[1]) as s:
    row=json.loads(s.conn.execute('SELECT data FROM row WHERE id=?',('1:0',)).fetchone()[0])
    sd.apply(s,[{'id':'1:0','op':'replace','data':{**row,'text':'changed elsewhere'}}],sd.version(s))
"""
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "cli")}
    subprocess.run([sys.executable, "-c", script, str(s.path)], env=env, check=True, capture_output=True, timeout=15)
    assert not consistent(s, "1:0")
    with Store(s.path) as again:
        assert not consistent(again, "1:0")


def test_verdicts_match_full_recomputation(store):
    s = store
    for row in ("1:0", "1:1", "2:0"):
        submit(s, row=row)
    def check():
        actual = {r["row"]: r["consistent"] for r in tr.list_rows(s)}
        with s.tx("test", "test.oracle", "read"):  # inside a transaction nothing is read from the index
            expected = {r["row"]: r["consistent"] for r in tr.list_rows(s)}
        assert actual == expected
        return actual
    assert all(check().values())
    s.put_knowledge("rule:one", None, {"note": "fact", "status": "adopted", "applies_to": {"rows": ["1:0"]}, "visibility": {"spoiler_free": True}})
    check()
    s.put_knowledge("rule:one", None, {}, deleted=True)
    check()
    s.put_knowledge("rule:all", None, {"note": "fact", "status": "adopted", "applies_to": {"global": True}, "visibility": {"spoiler_free": True}})
    assert not any(check().values())
    s.put_knowledge("rule:all", None, {}, deleted=True)
    assert all(check().values())
    guides.put_tag(s, "late", {"kind": "character", "speakers": ["001"]})
    s.put_knowledge("rule:late", None, {"note": "fact", "status": "adopted", "applies_to": {"tags": ["late"]}, "visibility": {"spoiler_free": True}})
    check()
    guides.put_tag(s, "late", {"kind": "character", "speakers": []})
    check()
    sd.apply(s, [{"id": "1:1", "op": "replace", "data": {**source_row(s, "1:1"), "text": "changed"}}], 0)
    check()


def test_losing_the_index_only_costs_recomputation(store, monkeypatch):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    status.release(s)
    for path in s.path.parent.glob("project.status.db*"):
        path.unlink()
    calls = computed(monkeypatch)
    assert consistent(s, "1:0") and calls
    calls.clear()
    assert consistent(s, "1:0") and not calls


def test_verdict_from_an_older_pass_is_not_kept(store):
    s = store
    submit(s)
    def compute():
        # Another process passes a write while this verdict is computed.
        status._open(s).execute("UPDATE meta SET value=CAST(value AS INTEGER)+1 WHERE key='generation'")
        return []
    assert status.bad(s, "stage:999", "1", compute) == []
    assert not status._open(s).execute("SELECT 1 FROM verdict WHERE owner='stage:999'").fetchone()


def test_moved_project_reuses_its_verdicts(tmp_path, source_dir, monkeypatch):
    with Store(tmp_path / "a" / "data" / "project.db", create=True) as s:
        s.init_meta({"name": "test", "target_language": "zh-Hans", "source_language": "ja"})
        s.replace_source(Source(source_dir))
        guides.put_tag(s, "bridge", {"kind": "content"})
        submit(s)
        assert consistent(s, "1:0")
    shutil.move(tmp_path / "a", tmp_path / "b")
    calls = computed(monkeypatch)
    with Store(tmp_path / "b" / "data" / "project.db") as s:
        assert consistent(s, "1:0") and not calls


def test_declared_binding_dependency_follows_its_rule(store):
    s = store
    rule = {"status": "adopted", "members": [{"id": "1:0", "quote": "橋"}], "target": {"status": "binding", "text": "桥"},
            "visibility": {"spoiler_free": True}}
    s.put_knowledge("rule:bridge", None, rule)
    submit(s, row="1:1", dependencies=[{"kind": "binding", "key": json.dumps(["rule:bridge", "1:0", "zh-Hans"])}])
    assert consistent(s, "1:1")
    s.put_knowledge("rule:bridge", None, {**rule, "target": {"status": "binding", "text": "大桥"}})
    assert not consistent(s, "1:1")


def oracle(s, block=None):
    found = {r["row"]: r["consistent"] for r in tr.list_rows(s, block=block)}
    with s.tx("test", "test.oracle", "read"):
        assert found == {r["row"]: r["consistent"] for r in tr.list_rows(s, block=block)}
    return found


def test_write_committed_during_a_pass_is_handled_by_the_next(store, monkeypatch):
    s = store
    submit(s)
    assert consistent(s, "1:0")
    s.put_knowledge("world:elsewhere", None, {"body": "x"})
    original, fired = status.affected, []
    def racing(store_, since, upto):
        found = original(store_, since, upto)
        if not fired:
            fired.append(1)
            with Store(s.path) as other:  # another session commits while this pass runs
                other.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
        return found
    monkeypatch.setattr(status, "affected", racing)
    tr.get(s, "1:0")
    monkeypatch.setattr(status, "affected", original)
    assert fired and oracle(s)["1:0"] is False


def test_knowledge_verdicts_follow_writes_that_reach_no_row(store):
    s = store
    s.put_knowledge("question:q", None, {"text": "谁?"})
    rev = s.put_knowledge("ruling:r", None, {"text": "答"}, dependencies=[{"kind": "knowledge", "key": "question:q"}])
    assert dependencies.stale(s, "knowledge:ruling:r", rev) == []
    s.put_knowledge("question:q", None, {"text": "改了"})
    assert [d["key"] for d in dependencies.stale(s, "knowledge:ruling:r", rev)] == ["question:q"]


def edition(s, **row):
    sd.apply(s, [{"kind": "block", "op": "add", "id": "b1.kids",
                  "data": {"id": "b1.kids", "order": 10 ** 12, "chapter": "c1", "title": None, "visible": [],
                           "edition": "kids", "derived_from": ["b1"]}},
                 {"op": "add", "id": "e1", "block": "b1.kids",
                  "data": {"id": "e1", "type": "text", "speaker_id": None, "text": "列車だ", **row}}], sd.version(s))


def test_edition_rows_follow_their_original_rows(store):
    s = store
    edition(s)
    s.put_knowledge("rule:r", None, {"type": "style", "status": "adopted", "refs": ["1:1"], "note": "列车",
                                     "visibility": {"spoiler_free": True}})
    submit(s, "e1", body="是列车")
    assert oracle(s, "b1.kids") == {"e1": True}
    sd.apply(s, [{"id": "1:1", "op": "exclude"}], sd.version(s))  # e1 no longer stands for 1:1
    assert oracle(s, "b1.kids") == {"e1": False}


def test_emptying_a_block_drops_its_block_text_verdicts(store):
    from emt.database.records import put_block_text
    s = store
    tid = put_block_text(s, "test", None, "note:x", "b2", "块备注", "test")
    assert dependencies.stale(s, f"text:{tid}", 1) == []
    row = json.loads(s.conn.execute("SELECT data FROM row WHERE id='2:0'").fetchone()[0])
    sd.apply(s, [{"id": "2:0", "op": "replace", "block": "b1", "data": row}], sd.version(s))
    assert dependencies.stale(s, f"text:{tid}", 1)


def test_settings_change_is_seen_even_with_the_same_size_and_time(store):
    s = store
    s.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
    submit(s)
    assert consistent(s, "1:0")
    project = s.path.parent.parent / "config" / "project.json"
    stat = project.stat()
    project.write_bytes(project.read_bytes().replace(b'"zh-Hans"', b'"zh-Hant"'))
    assert project.stat().st_size == stat.st_size
    os.utime(project, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert oracle(s)["1:0"] is False  # the term no longer applies to the default language


def test_reads_cached_before_another_commit_are_not_kept(store):
    from emt.consistency.inputs import operation
    from emt.knowledge import view as kv
    s = store
    submit(s)
    assert consistent(s, "1:0")
    def run():
        kv.live(s, "term")  # cached before the other session commits
        with Store(s.path) as other:
            other.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})  # 1:0 reads 橋を渡る
        return tr.get(s, "1:0")["consistent"]
    assert operation(s, run) is False
    assert oracle(s)["1:0"] is False


def test_write_rechecks_reads_cached_before_its_lock(store):
    from emt.consistency.inputs import operation
    from emt.errors import Conflict
    s = store
    def run():
        state = tr.get(s, "1:0")
        with Store(s.path) as other:
            sd.apply(other, [{"id": "1:0", "op": "replace", "data": {**source_row(other), "text": "changed"}}], sd.version(other))
        with pytest.raises(Conflict):
            tr.submit(s, "1:0", "initial", state["token"], expected_inputs=state["inputs"]["initial"], body="过桥")
    operation(s, run)
    assert tr.get(s, "1:0")["phase"] == "pending"


def test_edition_rows_read_only_their_originals_binding_member(store):
    s = store
    edition(s, derived_from=["1:0"])
    rule = {"status": "adopted", "members": [{"id": "1:0", "quote": "橋"}], "target": {"status": "binding", "text": "桥"},
            "visibility": {"spoiler_free": True}}
    s.put_knowledge("rule:bridge", None, rule)
    assert "bridge" in effective(s, "e1", "zh-Hans")["rules"]
    submit(s, "e1", body="是列车")
    assert oracle(s, "b1.kids") == {"e1": True}
    s.put_knowledge("rule:bridge", None, {**rule, "members": [*rule["members"], {"id": "2:0", "quote": "橋"}]})
    assert oracle(s, "b1.kids") == {"e1": True}  # another member joined: e1's binding is unchanged
    s.put_knowledge("rule:bridge", None, {**rule, "target": {"status": "binding", "text": "大桥"}})
    assert oracle(s, "b1.kids") == {"e1": False}
    s.put_knowledge("rule:bridge", None, {**rule, "target": {"status": "binding", "text": "桥", "language": "en"}})
    assert "bridge" not in effective(s, "e1", "zh-Hans")["rules"]  # the language guard applies to editions too


def test_index_of_another_history_with_the_same_seq_is_rebuilt(tmp_path, source_dir):
    data = tmp_path / "data"
    def open_store(create=False):
        return Store(data / "project.db", create=create)
    with open_store(create=True) as s:
        s.init_meta({"name": "test", "target_language": "zh-Hans", "source_language": "ja"})
        s.replace_source(Source(source_dir))
        submit(s)
    backup = tmp_path / "backup.db"
    shutil.copyfile(data / "project.db", backup)
    with open_store() as s:
        for n in range(2):
            s.put_knowledge(f"world:elsewhere{n}", None, {"body": "x"})
        assert consistent(s, "1:0")
    # Restore the database from the backup; the index stays, ahead of it.
    shutil.copyfile(backup, data / "project.db")
    with open_store() as s:
        s.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})  # reaches the index's seq anew
        s.put_knowledge("world:other", None, {"body": "x"})
        assert consistent(s, "1:0") is False and oracle(s)["1:0"] is False


def test_corrupt_index_is_recreated_and_a_failed_open_releases_the_file(store, monkeypatch):
    s = store
    submit(s)
    status.release(s)
    index = s.path.with_suffix(".status.db")
    for path in s.path.parent.glob("project.status.db*"):
        path.unlink()
    index.write_bytes(b"not a database" * 100)
    assert consistent(s, "1:0") and status._open(s) is not None
    assert status._open(s).execute("SELECT COUNT(*) FROM verdict").fetchone()[0]
    status.release(s)
    monkeypatch.setattr(status, "SCHEMA", "CREATE TABLE broken(")
    assert status._open(s) is None and consistent(s, "1:0")
    for path in s.path.parent.glob("project.status.db*"):
        path.unlink()  # no handle is left open on the index


def test_value_built_across_a_drop_is_not_cached(store):
    from emt.consistency.inputs import operation, memo
    from emt.knowledge import view as kv
    s = store
    def run():
        def build():
            found = len(kv.live(s, "term"))
            with Store(s.path) as other:
                other.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
            status.sync(s)  # drops the reads cached before the other session's commit
            return found
        assert memo(s, "terms", build) == 0
        return memo(s, "terms", lambda: len(kv.live(s, "term")))
    assert operation(s, run) == 1


def test_readiness_by_edition_matches_each_summary(store):
    from emt.workflows import products
    s = store
    edition(s)
    for phase in ("initial", "normalized", "final"):
        submit(s, "e1", phase, body="是列车")
    found = products.by_edition(s)
    assert [x["edition"] for x in found] == [None, "kids"]
    for scope in found:
        summary = products.summary(s, edition=scope["edition"])
        assert (scope["total"], scope["ready"]) == (summary["total"], summary["ready"])
    assert found[1] == {"edition": "kids", "total": 1, "ready": 1, "inconsistent": 0}


def test_superseded_knowledge_and_stage_dependencies_are_pruned(store):
    s = store
    for i in range(4):
        s.put_knowledge("world:w", None, {"body": f"v{i}", "refs": ["1:0"]})
    revs = [r[0] for r in s.conn.execute("SELECT DISTINCT revision FROM dependency WHERE owner='knowledge:world:w'")]
    assert revs == ["4"]
    for i in range(4):
        submit(s, "1:0", "initial", body=f"译文{i}")
    stage_owners = [r[0] for r in s.conn.execute("SELECT DISTINCT owner FROM dependency WHERE owner LIKE 'stage:%'")]
    assert len(stage_owners) == 1


def test_omitted_tag_kind_defaults_to_content_for_channel_permissions(store):
    from emt.workflows.loop import Loop
    s = store
    guides.put_tag(s, "sensitive", {"label": "敏感"})
    s.put_knowledge("blocktags:b1", None, {"tags": ["sensitive"]})
    s.put_config("loop:translate", {"tasks": [{"id": "b1", "block": "b1"}], "checks": {}, "confirmed": {},
                                    "channels": {"p1": {"model": "", "allowed_tags": [], "only_tags": None}}})
    assert Loop(s).can_read("p1", "b1") is False
