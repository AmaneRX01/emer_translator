import json
from pathlib import Path

import yaml

from conftest import review_before_translation, launch
from emt.database import Store
from emt.documents.guides import brief_text
from test_rewrite import packet_signature, run_compose
from test_translate import work_raw, work, GOOD_B1, loop, put, rows, run, submit  # noqa: F401  (fixture)


def define(project, tmp_path, tag, spec):
    path = tmp_path / f"{tag}.json"
    path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    return project("tags", "define", "demo", tag, "--input", path)


def guide(project, file, *args):
    return project("guide", "set", "demo", file, *args)


def manifest(project):
    return yaml.safe_load((project.layout.project("demo") / "guides.yaml").read_text(encoding="utf-8"))


def test_review_all_block_tags_before_publishing_guides(loop):
    project, u, channel = loop["project"], loop["u"], loop["p1"]
    put(u, "guide:system", {"body": "系统文案", "stages": ["translate"]})
    put(u, "guide:voice", {"body": "说话人口吻", "stages": ["translate"]})
    path = u / "routing.json"
    def show(plan):
        path.write_text(json.dumps(plan), encoding="utf-8")
        return run(u, "tag-plan", path.name)

    def apply(token):
        return run(u, "tag-apply", path.name, "--confirmed", token)

    project("loop", "channel", "demo", "p1")
    assert work(channel, "packet", "b1")[1]["briefing"] == []
    assert run(u, "status")[1]["guide_routing"] == "pending"
    plan = run(u, "tag-plan")[1]["template"]
    plan["tags"] = {"interface": {"kind": "register"}, "hero": {"kind": "character", "speakers": ["001"]}}
    plan["guides"] = {"system": ["interface"], "voice": ["hero"]}
    assert "尚未归类" in show(plan)[1]
    assert "b2" in show({**plan, "blocks": {"b1": []}})[1]
    assert "system" in show({**plan, "guides": {"voice": ["hero"]}, "blocks": {"b1": [], "b2": ["interface"]}})[1]
    plan["blocks"]["b2"] = ["interface"]
    code, preview = show(plan)
    assert code == 0, preview
    assert preview["blocks"] == {"b1": {"tags": ["hero"], "guides": {"translate": ["voice"]}},
                                 "b2": {"tags": ["interface"], "guides": {"translate": ["system"]}}}
    assert project("tags", "list", "demo")[1] == {"definitions": {}, "blocks": {}}
    put(u, "guide:system", {"body": "更新文案"})
    assert apply(preview["token"])[0] != 0
    assert work(channel, "packet", "b1")[1]["briefing"] == []
    token = show(plan)[1]["token"]
    assert apply(token)[0] == 0
    assert apply(token)[0] == 0
    assert run(u, "status")[1]["guide_routing"] == "applied"
    for bid, file in (("b1", "voice"), ("b2", "system")):
        assert [g["guide"] for g in project("guide", "preview", "demo", "translate", bid)[1]["briefing"]] == [file]
    assert [g["file"] for g in work(channel, "guides", "--at", "b1")[1]["guides"]] == ["voice"]
    assert submit(channel, rows("b1", GOOD_B1))[0] == 0
    assert [g["guide"] for g in work(channel, "packet", "b2")[1]["briefing"]] == ["system"]


def test_existing_global_guide_and_interrupted_publication(loop, tmp_path, monkeypatch):
    project, u = loop["project"], loop["u"]
    body = tmp_path / "system.md"
    body.write_text("菜单和署名。", encoding="utf-8")
    assert guide(project, "system", "--stage", "translate", "--body", body)[0] == 0
    plan = run(u, "tag-plan")[1]["template"]
    assert plan["guides"] == {"system": "*"}
    plan["tags"].update({"story": {"kind": "register"}, "system": {"kind": "register"}})
    plan["blocks"] = {"b1": ["story"], "b2": ["system"]}
    plan["guides"]["system"] = ["system"]
    (u / "p.json").write_text(json.dumps(plan), encoding="utf-8")
    token = run(u, "tag-plan", "p.json")[1]["token"]
    assert project("guide", "preview", "demo", "translate", "b1")[1]["briefing"]
    original = Path.replace
    def busy(path, target):
        if target.name == "guides.yaml":
            raise PermissionError("busy")
        return original(path, target)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", busy)
        assert "暂时无法更新" in run(u, "tag-apply", "p.json", "--confirmed", token)[1]
    # A fresh reader sees the committed manifest and block assignments together, even before retry.
    assert not project("guide", "preview", "demo", "translate", "b1")[1]["briefing"]
    data = project("guide", "preview", "demo", "translate", "b2")[1]
    assert data["briefing"][0]["via"] == ["system"]
    assert run(u, "tag-apply", "p.json", "--confirmed", token)[0] == 0
    assert manifest(project)["guides"][0]["tags"] == ["system"]


def test_guide_routing_in_actual_packets_after_speaker_override(project, tmp_path):
    translate, rewrite = "translate", "compose"
    root = project.layout.project("demo")
    body = root / "guides" / "voice" / "actor.md"
    body.parent.mkdir(parents=True, exist_ok=True)
    body.write_text("角色声口样例。", encoding="utf-8")
    assert define(project, tmp_path, "actor", {"kind": "character", "speakers": ["001"]})[0] == 0
    assert define(project, tmp_path, "old", {"kind": "character", "speakers": ["003"]})[0] == 0
    assert project("guide", "list", "demo")[1]["unlisted"] == ["voice/actor"]
    assert guide(project, "voice/actor", "--stage", translate, "--stage", rewrite + ".rewrite", "--stage", rewrite + ".normalize",
                 "--tag", "actor", "--tag", "old")[0] == 0
    assert project("guide", "list", "demo")[1]["unlisted"] == []
    assert {t["tag"] for t in project("guide", "preview", "demo", translate, "b1")[1]["tags"]} == {"actor", "old"}
    with Store(project.db()) as store:
        store.put_knowledge("speaker_override:1:1", None, {"row_id": "1:1", "target_speaker_id": "001"})

    def harness(stage, hid, *options):
        code, result, err = project("harness", "create", "demo", stage, "--id", hid, *options)
        assert code == 0, err
        return project.root / result["created"]

    def packet(directory, target, scope):
        reader = work if scope == translate else run_compose
        code, data = reader(directory, "packet", target)
        assert code == 0, data
        preview = project("guide", "preview", "demo", scope, "b1")[1]
        assert [t["tag"] for t in preview["tags"]] == ["actor"]
        assert [(i["guide"], i["via"], i["body"].strip()) for i in preview["briefing"]] == [
            ("voice/actor", ["actor"], "角色声口样例。")]
        if scope == translate:
            assert data["briefing"] == preview["briefing"]
        else:
            assert brief_text({"briefing": preview["briefing"]}) in data
        return data

    trans = harness(translate, "t")
    review_before_translation(project)
    assert project("loop", "add-blocks", "demo", "--block", "b1")[0] == 0
    assert project("loop", "channel", "demo", "t")[0] == 0
    assert [t["tag"] for t in packet(trans, "b1", translate)["tags"]] == ["actor"]
    assert submit(trans, rows("b1", GOOD_B1))[0] == 0
    writer = harness(rewrite, "w", "--role", "rewrite")
    normalizer = harness(rewrite, "n", "--role", "normalize")
    plan = tmp_path / "rewrite.json"
    plan.write_text(json.dumps({"source_stage": translate, "channels": [
        {"id": "edition", "sources": ["t"], "rewrite": "w", "normalize": "n"}],
        "tasks": [{"id": "sample", "channel": "edition", "block": "b1"}]}), encoding="utf-8")
    assert project("rewrite", "init", "demo", "--plan", plan)[0] == 0
    draft = packet(writer, "sample", rewrite + ".rewrite")
    (writer / "draft.txt").write_text("过桥。", encoding="utf-8")
    assert run_compose(writer, "submit", "sample", "draft.txt", "--expected-inputs", packet_signature(draft))[0] == 0
    packet(normalizer, "sample", rewrite + ".normalize")


def test_guides_reach_packets_by_stage_tag_and_horizon(loop, tmp_path):
    project, u, p1 = loop["project"], loop["u"], loop["p1"]
    root = project.layout.project("demo")
    assert define(project, tmp_path, "verse", {"label": "诗行", "kind": "register"})[0] == 0
    assert define(project, tmp_path, "mina", {"label": "ミナ", "kind": "character", "speakers": ["001"]})[0] == 0
    assert "只能有" in define(project, tmp_path, "bad", {"label": "x", "prompt": "旧字段"})[2]
    # Stage 4 writes each guide's body and its routing.
    put(u, "guide:translation/common", {"body": "# 通用\n短句。", "stages": ["translate"]})
    put(u, "guide:translation/late", {"body": "后文才知道。", "stages": ["translate"], "reveal_after": "b2"})
    put(u, "guide:voice/mina", {"body": "轻快。", "stages": ["translate"], "tags": ["mina"], "title": "ミナ 声口"})
    put(u, "guide:voice/mina", {"body": "轻快，短句。"})  # body only: the routing stays
    plan = run(u, "tag-plan")[1]["template"]
    plan["blocks"]["b2"] = ["verse"]
    plan["guides"].update({"translation/common": "*", "translation/late": "*"})
    (u / "routing.json").write_text(json.dumps(plan), encoding="utf-8")
    code, review = run(u, "tag-plan", "routing.json")
    assert code == 0, review
    assert run(u, "tag-apply", "routing.json", "--confirmed", review["token"])[0] == 0
    assert (root / "guides" / "translation" / "late.md").read_text(encoding="utf-8") == "后文才知道。\n"
    assert manifest(project)["guides"][1] == {"file": "translation/late", "stages": ["translate"], "reveal_after": "b2"}
    assert manifest(project)["tags"]["mina"] == {"label": "ミナ", "kind": "character", "speakers": ["001"]}
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert project("tags", "set", "demo", "b2", "--tag", "verse")[0] == 0
    body = tmp_path / "verse.md"
    body.write_text("诗行逐行对应原文。", encoding="utf-8")
    assert guide(project, "verse", "--title", "诗行", "--stage", "translate", "--stage", "compose.rewrite", "--tag", "verse",
                 "--body", body)[0] == 0
    assert "未定义的标签" in guide(project, "x", "--stage", "translate", "--tag", "nope")[2]
    assert "没有阶段/角色" in guide(project, "x", "--stage", "pilot")[2]
    assert "不是剧情块" in guide(project, "x", "--stage", "translate", "--reveal-after", "nope")[2]

    packet = work(p1, "packet")[1]
    assert [t["tag"] for t in packet["tags"]] == ["mina"]  # derived: speaker 001 talks in b1
    assert [(i["guide"], i["title"], i["via"]) for i in packet["briefing"]] == [
        ("translation/common", "通用", "*"), ("voice/mina", "ミナ 声口", ["mina"])]  # translation/late is beyond the horizon
    assert packet["briefing"][1]["body"] == "轻快，短句。\n"
    assert "ミナ 声口" in work_raw(p1, "brief")[1]
    assert "不在本通道已开放的视野内" in work(p1, "brief", "b2")[1]

    assert submit(p1, rows("b1", GOOD_B1))[0] == 0
    briefing = work(p1, "packet", "b2", "--section", "briefing")[1]["briefing"]
    assert [i["guide"] for i in briefing] == ["translation/common", "translation/late", "verse"]
    assert briefing[2] == {"guide": "verse", "title": "诗行", "via": ["verse"], "body": "诗行逐行对应原文。\n"}

    matrix = project("guide", "matrix", "demo")[1]["matrix"]
    assert matrix["translate"] == {"*": ["translation/common", "translation/late"], "mina": ["voice/mina"], "verse": ["verse"]}
    assert matrix["compose.rewrite"] == {"verse": ["verse"]}
    assert [i["guide"] for i in project("guide", "preview", "demo", "compose.rewrite", "b2")[1]["briefing"]] == ["verse"]
    assert "仍被指导文档使用" in project("tags", "define", "demo", "verse")[2]

    # The user edits bodies by hand; edits take effect at once and leave translations consistent.
    (root / "guides" / "verse.md").write_text("手改正文。\n", encoding="utf-8")
    briefing = work(p1, "packet", "b2", "--section", "briefing")[1]["briefing"]
    assert briefing[2]["body"] == "手改正文。\n"
    assert {t["block"]: t["state"] for t in work(p1, "status")[1]["tasks"]}["b1"] == "passed"
    (root / "guides" / "verse.md").write_bytes("手改".encode("gbk"))  # an unreadable guide is reported, never skipped
    code, err = work(p1, "guides", "--at", "b2")
    assert code != 0 and "guides/verse.md" in err
    (root / "guides" / "verse.md").write_text("手改正文。\n", encoding="utf-8")

    # Stage 4 hands a guide back: it is withheld until rewritten.
    assert run(u, "reopen-shared", "guide:voice/mina", "--reason", "补充")[0] == 0
    assert [i["guide"] for i in work(p1, "packet", "b1", "--section", "briefing")[1]["briefing"]] == ["translation/common"]
    put(u, "guide:voice/mina", {"body": "补充后的声口。"})
    assert [i["guide"] for i in work(p1, "packet", "b1", "--section", "briefing")[1]["briefing"]] == ["translation/common", "voice/mina"]
    assert run(u, "drop", "guide:voice/mina")[0] == 0
    assert not (root / "guides" / "voice" / "mina.md").exists()
    assert [g["file"] for g in manifest(project)["guides"]] == ["translation/common", "translation/late", "verse"]


def test_guide_roles(project, tmp_path):
    body = tmp_path / "b.md"
    body.write_text("看结构。", encoding="utf-8")
    assert "相对路径" in guide(project, "../b", "--stage", "translate", "--body", body)[2]
    assert guide(project, "empty", "--stage", "review.structure")[0] == 0  # routed before its body is written
    assert [g["body"] for g in project("guide", "list", "demo")[1]["guides"]] == [None]
    assert guide(project, "structure", "--title", "结构", "--stage", "review.structure", "--body", body)[0] == 0
    assert guide(project, "reading", "--title", "阅读", "--stage", "reading", "--body", body)[0] == 0
    assert [i["guide"] for i in project("guide", "preview", "demo", "review.structure", "b1")[1]["briefing"]] == ["structure"]
    assert project("guide", "preview", "demo", "review.semantic", "b1")[1]["briefing"] == []
    assert project("harness", "create", "demo", "reading", "--id", "r")[0] == 0
    r = project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-r"
    assert "[reading；全部块]" in launch(r, "brief")[1]
    assert project("guide", "remove", "demo", "reading")[0] == 0
    assert launch(r, "brief", "b1")[1].strip() == "（本块没有适用的翻译指导）"


def test_guide_hand_back_lifecycle_and_stage4_writes(loop, tmp_path):
    project, u = loop["project"], loop["u"]
    root = project.layout.project("demo")
    put(u, "guide:g1", {"body": "一", "stages": ["translate"]})
    put(u, "guide:g2", {"body": "二", "stages": ["translate"]})
    for key in ("guide:g1", "guide:g2"):
        assert run(u, "reopen-shared", key, "--reason", "重做")[0] == 0
    listed = project("guide", "list", "demo")[1]
    assert listed["guides"] == [] and listed["returned"] == ["g1", "g2"]
    body = tmp_path / "g1.md"
    body.write_text("用户重写", encoding="utf-8")
    assert project("guide", "set", "demo", "g1", "--stage", "translate", "--body", body)[0] == 0  # the user's write settles it
    assert run(u, "drop", "guide:g2")[0] == 0                                                     # so does removing it
    assert [g["file"] for g in project("guide", "list", "demo")[1]["guides"]] == ["g1"]
    assert not [t for t in run(u, "status")[1]["pending"] if t["kind"] == "guide"]
    (u / "e.json").write_text(json.dumps({"key": "guide:g1", "data": {"body": "x", "tags": ["verse"]}}), encoding="utf-8")
    assert "须同时写明 stages" in run(u, "put", "e.json")[1]
    (u / "e.json").write_text(json.dumps({"key": "guide:g1", "data": None}), encoding="utf-8")
    assert "markdown 正文" in run(u, "put", "e.json")[1]
    assert (root / "guides" / "g1.md").read_text(encoding="utf-8") == "用户重写\n"


def test_guide_problems_are_reported_not_hidden(project, tmp_path):
    root = project.layout.project("demo")
    assert "speakers 必须是" in define(project, tmp_path, "mina", {"kind": "character", "speakers": "001"})[2]
    (root / "guides").mkdir(exist_ok=True)
    (root / "guides" / "诗行.md").write_text("名字不能登记", encoding="utf-8")
    body = tmp_path / "a.md"
    body.write_text("正文", encoding="utf-8")
    assert guide(project, "a", "--stage", "translate", "--body", body)[0] == 0
    manifest_file = root / "guides.yaml"
    manifest_file.write_text(manifest_file.read_text(encoding="utf-8").replace("[translate]", "[translate, pilot]"), encoding="utf-8")
    listed = project("guide", "list", "demo")[1]
    assert listed["invalid"] == ["诗行"] and listed["unlisted"] == []
    assert listed["problems"] == ["a: 没有阶段/角色 pilot"]
    from emt.knowledge.service import shared
    with Store(project.db()) as s:  # a stage-4 ruling may name the guide a style proposal became
        assert shared(s, "guide:a") and not shared(s, "guide:nope")


def test_unreadable_guide_body_is_reported_not_fatal(project, tmp_path):
    root = project.layout.project("demo")
    good, bad = tmp_path / "good.md", tmp_path / "bad.md"
    good.write_text("逐行对应。", encoding="utf-8")
    bad.write_text("初稿", encoding="utf-8")
    assert guide(project, "good", "--stage", "translate", "--body", good)[0] == 0
    assert guide(project, "bad", "--stage", "compose", "--body", bad)[0] == 0
    (root / "guides" / "bad.md").write_bytes("改写".encode("gbk"))  # saved by an editor in a legacy code page
    (root / "guides" / "loose.md").write_bytes(b"\xff\xfe\x00x")
    code, listed, err = project("guide", "list", "demo")
    assert code == 0, err
    assert [p.split(":")[0] for p in listed["problems"]] == ["guides/bad.md", "guides/loose.md"]
    entry = next(g for g in listed["guides"] if g["file"] == "bad")
    assert entry["body"] is None and "UTF-8" in entry["unreadable"]
    assert [i["guide"] for i in project("guide", "preview", "demo", "translate", "b1")[1]["briefing"]] == ["good"]
    code, _, err = project("guide", "preview", "demo", "compose.rewrite", "b1")  # never a briefing silently missing it
    assert code != 0 and "guides/bad.md" in err and "UTF-8" in err
