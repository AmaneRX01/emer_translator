import pytest

from conftest import source_row
from emt.documents import catalog as docs, guides
from emt.workflows import products
from emt.errors import Conflict, ToolError
from emt.database import translations as tr, source_delta as sd


def submit(s, row="1:0", phase="initial", body="过桥", **kwargs):
    state=tr.get(s,row,kwargs.get("language"))
    return tr.submit(s,row,phase,state["token"],expected_inputs=state["inputs"][phase],body=body,**kwargs)


def test_stages_have_consistency_not_business_versions(store):
    s=store
    for p in tr.PHASES:
        result=submit(s,phase=p)
        assert result["phase"]==p and result["current"]["consistent"] is True
        assert not {"rev","version","m","knowledge","source_ref"} & set(result)
        assert not {"rev","version","m","knowledge","source_ref"} & set(result["current"])
    assert s.conn.execute("SELECT COUNT(*) FROM text").fetchone()[0]==1
    assert not {"rev","m","version"} & set(tr.history(s,"1:0")[0])


def test_unrelated_information_does_not_invalidate(store):
    s=store
    initial=submit(s)
    s.put_knowledge("rule:other",None,{"title":"别的路线","body":"无关信息","status":"adopted","applies_to":{"rows":["2:0"]},"visibility":{"spoiler_free":True}})
    s.put_knowledge("term:不存在",None,{"source":"不存在","target":"unrelated"})
    sd.apply(s,[{"op":"replace","id":"2:0","data":{**source_row(s,"2:0"),"text":"別の物語"}}],0)
    assert tr.get(s,"1:0")["current"]["consistent"]
    assert tr.get(s,"1:0")["inputs"]["initial"]==initial["inputs"]["initial"]


def test_new_applicable_information_and_revert(store):
    s=store
    submit(s)
    s.put_knowledge("rule:new",None,{"title":"过桥","body":"新发现","status":"adopted","applies_to":{"rows":["1:0"]},"visibility":{"spoiler_free":True}})
    assert not tr.get(s,"1:0")["phases"]["initial"]["consistent"]
    s.put_knowledge("rule:new",None,{},deleted=True)
    assert tr.get(s,"1:0")["current"]["consistent"]
    original=source_row(s)
    patch=sd.apply(s,[{"op":"replace","id":"1:0","data":{**original,"text":"川を渡る"}}],0)
    assert not tr.get(s,"1:0")["phases"]["initial"]["consistent"]
    sd.revert(s,patch["patches"][0],1)
    assert tr.get(s,"1:0")["current"]["consistent"]


def test_upstream_equal_content_restores_downstream(store):
    s=store
    for p in tr.PHASES:
        submit(s,phase=p)
    submit(s,body="越过桥")
    assert not tr.get(s,"1:0")["phases"]["final"]["consistent"]
    submit(s,body="过桥")
    state=tr.get(s,"1:0")
    assert state["phase"]=="final" and state["consistent"]


def test_user_files_never_enter_signatures(store):
    s=store
    meta=s.path.parent.parent / "meta" / "policy.md"
    meta.parent.mkdir(exist_ok=True)
    meta.write_text("说明",encoding="utf-8")
    guides.put_tag(s,"other",{"kind":"character","label":"另一人物","speakers":["003"]})
    guides.put_guide(s,"voice/other",{"stages":["translate"],"tags":["other"]},"轻声。")
    submit(s)
    submit(s,row="1:1")
    meta.write_text("改写说明",encoding="utf-8")
    guides.put_guide(s,"voice/other",{"stages":["translate","review"]},"高声。")
    assert tr.get(s,"1:0")["current"]["consistent"] and tr.get(s,"1:1")["current"]["consistent"]
    assert docs.meta(s)["policy.md"]=="改写说明"
    for key in ("meta:policy.md","guide:voice/other","tagdef:other"):
        with pytest.raises(ToolError,match="外部"):
            s.put_knowledge(key,"数据库覆盖",{})
    assert not s.conn.execute("SELECT 1 FROM sqlite_master WHERE name='document_snapshot'").fetchone()


def test_field_dependency_ignores_unread_fields(store):
    s=store
    s.put_knowledge("world:person",None,{"title":"人物","body":"事实","notes":"旧批注"})
    deps=[{"kind":"knowledge","key":"world:person","path":"/body"}]
    submit(s,dependencies=deps)
    s.put_knowledge("world:person",None,{"title":"人物","body":"事实","notes":"新批注"})
    assert tr.get(s,"1:0")["current"]["consistent"]
    s.put_knowledge("world:person",None,{"title":"人物","body":"事实变化","notes":"新批注"})
    assert not tr.get(s,"1:0")["phases"]["initial"]["consistent"]


def test_input_compare_and_swap_and_current_export(store,tmp_path):
    s=store
    state=tr.get(s,"1:0")
    sd.apply(s,[{"op":"replace","id":"1:0","data":{**source_row(s),"text":"改写"}}],0)
    with pytest.raises(Conflict):
        tr.submit(s,"1:0","initial",state["token"],expected_inputs=state["inputs"]["initial"],body="旧输入的结果")
    for row in ("1:0","1:1","2:0"):
        for phase in tr.PHASES:
            submit(s,row,phase)
    out=tmp_path / "out.json"
    assert products.export(s,out)["rows"]==3


def test_configurations_live_only_in_files(store):
    s=store
    s.put_config("loop:translate",{"tasks":[],"channels":{}})
    assert s.config_item("loop:translate")["data"]=={"tasks":[],"channels":{}}
    assert s.knowledge_item("loop:translate") is None
    with pytest.raises(ToolError,match="外部"):
        s.put_knowledge("loop:translate",None,{"tasks":["bad"]})


def test_expanding_applicability_does_not_change_existing_path(store):
    s=store
    fact={"title":"事实","body":"同一事实","status":"adopted","applies_to":{"rows":["1:0"]},"visibility":{"spoiler_free":True}}
    s.put_knowledge("rule:fact",None,fact)
    submit(s)
    submit(s,row="2:0")
    s.put_knowledge("rule:fact",None,{**fact,"status":"adopted","applies_to":{"rows":["1:0","2:0"]}})
    assert tr.get(s,"1:0")["current"]["consistent"]
    assert not tr.get(s,"2:0")["phases"]["initial"]["consistent"]


def test_null_input_is_different_from_missing_input(store):
    s=store
    s.put_knowledge("world:nullable",None,{"body":None})
    submit(s,dependencies=[{"kind":"knowledge","key":"world:nullable","path":"/body"}])
    assert tr.get(s,"1:0")["current"]["consistent"]
    s.put_knowledge("world:nullable",None,{"other":"字段已删除"})
    assert not tr.get(s,"1:0")["phases"]["initial"]["consistent"]


def test_tag_definitions_still_select_tag_scoped_knowledge(store):
    s=store
    guides.put_tag(s,"other",{"kind":"character","label":"另一人物","speakers":["003"]})
    s.put_knowledge("rule:other",None,{"body":"事实","status":"adopted","applies_to":{"tags":["other"]},"visibility":{"spoiler_free":True}})
    submit(s)
    submit(s,row="1:1")
    guides.put_tag(s,"other",{"kind":"character","label":"另一人物","speakers":["999"]})
    assert tr.get(s,"1:0")["current"]["consistent"]
    assert not tr.get(s,"1:1")["phases"]["initial"]["consistent"]
