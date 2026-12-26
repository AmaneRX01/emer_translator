from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import closing
import sqlite3
import pytest
from emt.errors import Conflict, ToolError
from emt.validation.source import Source
from emt.database import Store, records, schema, translations as tr
from test_consistency import submit

@pytest.fixture
def store(tmp_path,source_dir):
    with Store(tmp_path/"p.db",create=True) as s:
        s.init_meta({"name":"p","target_language":"zh-Hans"})
        s.replace_source(Source(source_dir))
        yield s


def test_languages_and_rows_are_independent(store):
    for phase in tr.PHASES:
        submit(store,phase=phase)
    chinese=tr.get(store,"1:0")
    submit(store,language="en",body="Cross the bridge")
    submit(store,row="1:1",body="黑色列车")
    assert tr.get(store,"1:0")==chinese
    assert tr.get(store,"1:0","en")["phase"]=="initial"
    assert tr.get(store,"2:0")["phase"]=="pending"


def test_stages_and_noop_are_atomic(store):
    with pytest.raises(ToolError):
        submit(store,phase="normalized")
    assert store.conn.execute("SELECT COUNT(*) FROM text").fetchone()[0]==0
    first=submit(store)
    count=store.latest_seq()
    assert submit(store)["current"]["id"]==first["current"]["id"]
    assert store.latest_seq()==count
    with pytest.raises(ToolError,match="本句"):
        other=tr.get(store,"1:1")
        tr.submit(store,"1:1","initial",other["token"],expected_inputs=other["inputs"]["initial"],use=first["current"]["text"])


def test_concurrent_writers_do_not_lose_updates(store):
    state=tr.get(store,"1:0")
    gate=Barrier(2)
    def write(body):
        with Store(store.path) as connection:
            gate.wait()
            try:
                tr.submit(connection,"1:0","initial",state["token"],expected_inputs=state["inputs"]["initial"],body=body)
                return "ok"
            except Conflict:
                return "conflict"
    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(write,["甲","乙"]))=={"ok","conflict"}
    assert len(tr.history(store,"1:0"))==1


def test_alternatives_do_not_displace_selection(store):
    for track,body in (("channel:a","甲"),("channel:b","乙")):
        records.put_texts(store,track,"translate",None,[{"row":"1:0","body":body}],"user")
    state=tr.get(store,"1:0")
    assert state["current"]["body"]=="甲"
    tid=records.current_texts(store,"channel:b")["1:0"]["id"]
    records.decide(store,"final",[{"anchor":"row:1:0","text":tid}],"user")
    records.put_texts(store,"channel:a","translate",None,[{"row":"1:0","body":"修改其他候选"}],"user")
    assert tr.get(store,"1:0")["current"]["body"]=="乙"



def test_cli_uses_current_inputs(project):
    state=project("translation","get","demo","1:0")[1]
    result=project("translation","submit","demo","1:0","--phase","initial","--expected",state["token"],
                   "--expected-inputs",state["inputs"]["initial"],"--body","过桥")
    assert result[0]==0,result[2]
    assert result[1]["current"]["consistent"]
    assert project("knowledge","freeze","demo")[0]==2


def test_decision_on_identical_body_different_text_id_survives(store):
    for track in ("channel:a", "channel:b"):
        records.put_texts(store, track, "translate", None, [{"row": "1:0", "body": "过桥"}], "user")
    tid_a = records.current_texts(store, "channel:a")["1:0"]["id"]
    tid_b = records.current_texts(store, "channel:b")["1:0"]["id"]
    assert tid_a != tid_b
    records.decide(store, "review", [{"anchor": "row:1:0", "text": tid_a}], "user")
    records.decide(store, "review", [{"anchor": "row:1:0", "text": tid_b}], "user")
    decided = records.current_decisions(store, ["row:1:0"])
    assert decided["row:1:0"]["text"] == tid_b
    assert tr.get(store, "1:0")["phases"]["final"]["text"] == tid_b


def test_candidate_auto_promotes_after_withdrawal(store):
    records.put_texts(store, "channel:a", "translate", None, [{"row": "1:0", "body": "甲"}], "user")
    tid_a = records.current_texts(store, "channel:a")["1:0"]["id"]
    with store.tx("user", records.WITHDRAWAL, "b1"):
        records.withdraw_texts(store, [tid_a])
    assert tr.get(store, "1:0")["phase"] == "pending"
    records.put_texts(store, "channel:b", "translate", None, [{"row": "1:0", "body": "乙"}], "user")
    assert tr.get(store, "1:0")["current"]["body"] == "乙"
