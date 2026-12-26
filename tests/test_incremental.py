from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from conftest import source_row
from emt.workflows import products
from emt.errors import Conflict, ToolError
from emt.database import Store, source_delta as sd, translations as tr, dependencies
from test_consistency import submit


def dump(s):
    tables=[r[0] for r in s.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t:[tuple(r) for r in s.conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid')] for t in tables}


def test_writes_and_business_history_live_in_the_main_database(store):
    s=store
    submit(s)
    s.put_knowledge("world:person",None,{"title":"人物","body":"事实"})
    sd.apply(s,[{"op":"replace","id":"1:0","data":{**source_row(s),"text":"新しい原文"}}],0)
    with closing(sqlite3.connect(f"{s.path.as_uri()}?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM text").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM stage_record").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM source_patch").fetchone()[0] == 1
        assert conn.execute("SELECT MAX(seq) FROM event").fetchone()[0] == s.latest_seq()
    assert not s.path.with_suffix(".delta.db").exists()
    assert not s.path.with_suffix(".view.db").exists()


def test_patch_batch_exclusion_revert_and_atomic_validation(store):
    s=store
    submit(s)
    state=tr.get(s,"1:0")
    added=sd.apply(s,[{"op":"add","id":"new","block":"b1","after":"1:0","data":{"id":"new","type":"text","speaker_id":None,"text":"追加"}}],0)
    assert [r["id"] for r in s.rows("b1")]==["1:0","new","1:1"]
    assert tr.get(s,"1:0")["current"]["consistent"]
    removed=sd.apply(s,[{"op":"exclude","id":"new"}],1)
    sd.revert(s,removed["patches"][0],2)
    assert [r["id"] for r in s.rows("b1")]==["1:0","new","1:1"]
    before=dump(s)
    with pytest.raises(ToolError):
        sd.apply(s,[{"op":"exclude","id":"new"},{"op":"replace","id":"1:0","data":{"id":"1:0","type":"bad","speaker_id":None,"text":"bad"}}],3)
    assert dump(s)==before
    with pytest.raises(Conflict):
        sd.revert(s,added["patches"][0],3)


def test_reverting_an_edit_after_an_exclusion_keeps_the_row_in_place(store):
    s=store
    sd.apply(s,[{"op":"add","id":"x","block":"b1","after":"1:1","data":{"id":"x","type":"text","speaker_id":None,"text":"x"}}],0)
    sd.apply(s,[{"op":"exclude","id":"1:0"}],1)
    edit=sd.apply(s,[{"op":"replace","id":"1:1","data":{**source_row(s,"1:1"),"text":"改"}}],2)
    sd.revert(s,edit["patches"][0],3)
    assert [r["id"] for r in s.rows("b1")]==["1:1","x"]
    assert source_row(s,"1:1")["text"]!="改"


def test_a_block_without_order_is_a_validation_error(store):
    with pytest.raises(ToolError, match="order"):
        sd.apply(store,[{"kind":"block","op":"add","id":"bx","data":{"id":"bx","kind":"story","title":"x"}}],0)


def test_an_extra_line_that_is_not_an_object_is_a_validation_error(store):
    with pytest.raises(ToolError, match="JSON 对象"):
        sd.apply(store,[{"kind":"extra","op":"add","id":"choices.jsonl","data":"[1]\n"}],0)


def test_deleted_rows_keep_history_but_leave_current_export(store,tmp_path):
    s=store
    for row in ("1:0","1:1","2:0"):
        for phase in tr.PHASES:
            submit(s,row,phase)
    sd.apply(s,[{"op":"exclude","id":"1:1"}],0)
    assert tr.get(s,"1:1")["phase"]=="excluded"
    assert len(tr.history(s,"1:1"))==3
    out=tmp_path/"current.json"
    assert products.export(s,out)["rows"]==2
    assert [r["id"] for r in json.loads(out.read_text(encoding="utf-8"))]==["1:0","2:0"]


def test_world_evidence_and_binding_discovery(store):
    s=store
    dependencies.apply_knowledge(s,"world:person",{"title":"人物","body":"事实"},"missing",[{"kind":"source","key":"1:0"}])
    s.put_knowledge("rule:bridge",None,{"members":[{"id":"1:0","quote":"橋"}],"target":{"status":"binding","text":"桥"}})
    submit(s,row="2:0",dependencies=[{"kind":"knowledge","key":"world:person","path":"/body"}])
    sd.apply(s,[{"op":"replace","id":"1:0","data":{**source_row(s),"text":"川を渡る"}},
                {"op":"add","id":"new","block":"b2","data":{"id":"new","type":"text","speaker_id":None,"text":"橋を渡る"}}],0)
    assert not tr.get(s,"2:0")["phases"]["initial"]["consistent"]
    assert any(i["kind"]=="binding.discovery" and i["data"]["rows"]==["new"] for i in dependencies.impacts(s))


def test_event_failure_rolls_back_everything(store):
    s=store
    before=dump(s)
    s.conn.execute("CREATE TRIGGER fail_event BEFORE INSERT ON event "
                   "BEGIN SELECT RAISE(ABORT, 'interrupted'); END")
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        sd.apply(s,[{"op":"exclude","id":"1:1"}],0)
    assert dump(s)==before


def test_cli_patch_uses_content_token(project,tmp_path):
    token=project("source","history","demo")[1]["token"]
    patch=tmp_path/"patch.json"
    patch.write_text(json.dumps({"expected":token,"operations":[{"op":"exclude","id":"1:1"}]}),encoding="utf-8")
    code,result,err=project("source","apply","demo",patch)
    assert code==0,err
    assert "version" not in result
    assert project("source","revert","demo",result["patches"][0],"--expected",result["token"])[0]==0


def test_review_resolution_rejects_outdated_content_token(store):
    s = store
    before = sd.token(s)
    sd.apply(s, [{"op": "replace", "id": "1:0", "data": {**source_row(s), "text": "changed"}}], 0)
    impact = dependencies.impacts(s)[0]["id"]
    with pytest.raises(Conflict):
        dependencies.resolve(s, impact, sd.version(s), "reviewed", expected_token=before)
    assert not s.conn.execute("SELECT 1 FROM impact_resolution").fetchone()
    dependencies.resolve(s, impact, sd.version(s), "reviewed", expected_token=sd.token(s))
    assert dependencies.impacts(s)[0]["status"] == "reviewed"


CRASH = """
import os, sys
sys.path.insert(0, sys.argv[2])
from emt.database import Store
with Store(sys.argv[1]) as s:
    with s.tx("child", "test.crash", "meta") as conn:
        conn.execute("INSERT INTO meta(key,value) VALUES ('crash', 'true')")
        if sys.argv[3] == "before":
            os._exit(3)
    os._exit(3)
"""


@pytest.mark.parametrize("boundary", ["before", "after"])
def test_crashed_writer_leaves_only_committed_data_and_events(store, boundary):
    s = store
    cli = str(Path(__file__).resolve().parents[1] / "cli")
    seq = s.latest_seq()
    assert subprocess.run([sys.executable, "-c", CRASH, str(s.path), cli, boundary], timeout=10).returncode == 3
    committed = boundary == "after"
    assert bool(s.conn.execute("SELECT 1 FROM meta WHERE key='crash'").fetchone()) == committed
    assert s.latest_seq() == seq + committed
    s.put_knowledge("world:after", None, {"body": "later"})
    assert s.knowledge_item("world:after")
