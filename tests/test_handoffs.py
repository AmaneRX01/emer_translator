"""Exercise the text that actually crosses role boundaries, not just the controller JSON."""

# ruff: noqa: F811 -- pytest injects the imported fixtures into matching parameters.

import json
from pathlib import Path

from conftest import call, launch
from test_reading import reader, submit as read_submit  # noqa: F401 (fixture)
from test_rewrite import rewrite, packet_signature, normalize_output  # noqa: F401 (fixture)
from test_translate import put
from test_adapt import rewrite as adapt_write
from test_final import final, final_plan  # noqa: F401 (fixtures)
from test_ui_workflow import server, call as http  # noqa: F401 (fixture)


def output(directory, *args):
    code, out, err = launch(directory, *args)
    assert code == 0, err or out
    return out


def test_findings_go_to_world_author_only_after_reading(reader):
    def reading(block, rid, name):
        data = {
            "block": block,
            "summary": block + "梗概",
            "refs": [rid],
            "findings": [{"kind": "foreshadowing", "status": "inferred", "note": name, "quote": "橋", "refs": [rid]}],
        }
        assert read_submit(reader, "reading", data)[0] == 0

    reading("b1", "1:0", "疑似伏笔")
    assert launch(reader, "summaries")[0] == 1
    reading("b2", "2:0", "后文疑点")
    assert "疑似伏笔" not in output(reader, "context", "b2")
    first = output(reader, "summaries", "--limit", "1")
    assert "b1 [foreshadowing/inferred] 疑似伏笔（1:0）「橋」" in first
    assert "后文疑点" not in first and "summaries --page 2 --limit 1" in first
    second = output(reader, "summaries", "--page", "2", "--limit", "1")
    assert "后文疑点" in second and "b1梗概" not in second and "疑似伏笔" not in second


def test_rules_and_voice_metadata_are_role_specific(rewrite, tmp_path):
    from conftest import edit_row
    from test_translate import rows, submit

    p, w, n = rewrite["project"], rewrite["w"], rewrite["n"]
    root = w.parent.parent
    u = root / "stage-4-unification" / "harness-u"
    d = root / "stage-5-translate" / "harness-p1"
    edit_row(
        p.db(),
        "1:1",
        type="mixed",
        continuation_of="1:0",
        text="黒い列車\n二行目",
        segments=[
            {"type": "narration", "start": 0, "end": 5},
            {"type": "inner_voice", "start": 5, "end": 8, "speaker_id": None, "speaker_name": "船長"},
        ],
    )
    put(u, "term:橋", {"source": "橋", "target": "桥", "avoid": ["桥梁"], "note": "沿用简称"})
    put(
        u,
        "rule:diff",
        {
            "id": "diff",
            "type": "difference_protection",
            "scope": "桥名",
            "status": "adopted",
            "note": "两处称呼",
            "refs": ["1:0"],
            "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "三つの橋"}],
            "sources": [],
            "visibility": {"spoiler_free": True},
        },
    )
    seq = rows("b1", {"1:0": "过桥", "1:1": "列车。\n第二行。"})
    assert submit(d, seq)[0] == 0
    first = output(d, "packet", "b1")
    draft = output(w, "packet", "a.b1")
    assert "[续接 1:0] [混合声口 narration → inner_voice·船長] 列车。\n第二行。" in draft
    assert "[1:0] ミナ：过桥" in draft
    assert "黒い列車" not in draft
    assert "橋 | 桥 | 避免：桥梁 | 沿用简称" in draft
    (w / "d.txt").write_text("过桥。列车。第二行。", encoding="utf8")
    output(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(draft))
    normal = output(n, "packet", "a.b1")
    for packet in (first, normal):
        assert "【逐字复现】" in packet and "【差异保护】" in packet and "【概念一致】" in packet
        assert "三つの橋" not in packet and "[续接 1:0]" in packet and "船長" in packet
    plan = tmp_path / "review.json"
    plan.write_text(json.dumps(dict(blocks=["b1"], core="channel:p1", alternatives=["rewrite:a"])))
    assert p("review", "init", "demo", "--plan", plan)[0] == 0
    for role in ("semantic", "structure"):
        directory = Path(p("harness", "create", "demo", "review", "--role", role, "--id", role)[1]["created"])
        audit = output(directory, "packet", "b1", "--row", "1:1")
        assert "续接 1:0" in audit and "[分段 inner_voice | - | 船長]" in audit
        assert "橋を渡る" not in audit and "两处称呼" not in audit
        if role == "structure":
            assert "原文 2 行，译文 2 行" in audit


def test_only_current_local_decisions_reach_compose(rewrite):
    p, w, n = rewrite["project"], rewrite["w"], rewrite["n"]
    d = w.parent.parent / "stage-5-translate" / "harness-p1"

    def local(block, rid, resolution):
        iid = str(
            call(d, "ask", "--block", block, "--row", rid, "--title", "主语", "--body", "不应转发的讨论")[1]["id"]
        )
        item = p("board", "edit", "demo", iid, "--rev", "1", "--status", "resolved", "--resolution", resolution)[1]
        assert p("board", "decide", "demo", iid, "local", "--rev", str(item["rev"]))[0] == 0
        return iid, str(item["rev"])

    original = output(w, "packet", "a.b1")
    iid, rev = local("b1", "1:0", "此处不补主语")
    assert p("board", "add", "demo", "--block", "b1", "--title", "待决", "--body", "尚未解决")[0] == 0
    other = p("board", "add", "demo", "--block", "b2", "--title", "另块", "--body", "其他块")[1]["id"]
    assert p("board", "edit", "demo", other, "--rev", 1, "--status", "resolved", "--resolution", "后文秘密")[0] == 0
    assert p("board", "decide", "demo", other, "local", "--rev", 2)[0] == 0
    draft = output(w, "packet", "a.b1")
    assert "[1:0] ミナ：过桥" in draft and "[1:1]" not in draft
    (w / "d.txt").write_text("过桥。黑色列车。", encoding="utf8")
    assert launch(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(original))[0] != 0
    output(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(draft))
    normal = output(n, "packet", "a.b1")
    for packet in (draft, normal):
        assert packet.count("1:0：此处不补主语") == 1
        assert all(token not in packet for token in ("后文秘密", "尚未解决", "不应转发的讨论"))
    file = normalize_output(normal)
    (n / file).write_text(json.dumps({"rows": [{"id": "1:0", "target": "过桥"}, {"id": "1:1", "target": "黑色列车"}]}))
    output(n, "submit", "a.b1", file)
    assert p("rewrite", "check", "demo")[0] == 0
    assert p("board", "reply", "demo", iid, "补充说明")[0] == 0
    assert p("rewrite", "check", "demo")[0] == 0
    assert p("board", "edit", "demo", iid, "--rev", rev, "--resolution", "待重新确认")[0] == 0
    assert p("rewrite", "check", "demo")[0] == 1
    assert "本块用户裁定" not in output(w, "packet", "a.b1")
    assert launch(n, "submit", "a.b1", file)[0] != 0


def test_reader_report_is_user_only(final, server):
    reader = final["reader"]
    assert http(server + "reader-reports")[1]["reports"] == []
    for block in ("b1", "b2"):
        (reader / "s.txt").write_text(block + "的读者梗概", encoding="utf8")
        output(reader, "submit", block, "s.txt")
    (reader / "report.md").write_text("另记的称谓疑点", encoding="utf8")
    assert "report.md" in output(reader, "handoff")
    assert "另记的称谓疑点" not in output(final["synopsis"], "packet", "b1")
    assert "另记的称谓疑点" not in str(http(server + "decide/review?block=b1")[1])
    code, data, headers = http(server + "reader-reports")
    assert code == 200 and data["reports"][0]["body"] == "另记的称谓疑点"
    assert headers["Cache-Control"] == "no-store"
    assert final["project"]("harness", "disable", "demo", "f-reader")[0] == 0
    assert http(server + "reader-reports")[1]["reports"] == []


def test_edition_guides_are_scoped_in_both_roles(make_adapt, tmp_path, server):
    a = make_adapt(editions=[dict(id=e, rewrite="w", normalize="n") for e in ("kids", "classic")])
    p, w, n = a["project"], a["w"], a["n"]
    body = tmp_path / "kids.md"
    body.write_text("短句优先", encoding="utf8")
    assert p("guide", "set", "demo", "short", "--stage", "adapt", "--edition", "kids", "--body", body)[0] == 0
    assert p("guide", "set", "demo", "oops", "--stage", "translate", "--edition", "kids")[0] != 0
    u = w.parent.parent / "stage-4-unification" / "harness-u"
    put(u, "guide:voice", {"body": "儿童版对白", "stages": ["adapt.normalize"], "editions": ["kids"]})
    plan = {
        "tags": {"scene": {"kind": "register"}},
        "blocks": {"b1": ["scene"], "b2": ["scene"]},
        "guides": {"short": "*", "voice": "*"},
    }
    (u / "routing.json").write_text(json.dumps(plan))
    assert "仅版本 kids" in output(u, "tag-plan", "routing.json")
    token = call(u, "tag-plan", "routing.json")[1]["token"]
    output(u, "tag-apply", "routing.json", "--confirmed", token)
    assert (
        http(server + "guide/set", dict(file="classic", stage=["adapt"], edition=["classic"], text="使用文言"))[0]
        == 200
    )
    assert http(server + "guide/set", dict(file="all", stage=["adapt"], text="保留人物"))[0] == 200
    assert (
        http(
            server + "guide/set",
            dict(file="late", stage=["adapt"], edition=["kids"], text="后文秘密", reveal_after="b2"),
        )[0]
        == 200
    )
    assert http(server + "guides")[1]["editions"] == ["kids", "classic"]
    assert "使用文言" not in str(http(server + "guide/preview?scope=adapt.rewrite&block=b1&edition=kids")[1])
    assert [
        g["guide"] for g in p("guide", "preview", "demo", "adapt.rewrite", "b1", "--edition", "kids")[1]["briefing"]
    ] == ["short", "all"]
    assert "短句优先" not in output(w, "brief", "b1")
    for edition, wanted, hidden in [("kids", "短句优先", "使用文言"), ("classic", "使用文言", "短句优先")]:
        task = edition + ".b1"
        adapt_write(w, task, "橋を渡る")
        for role in (w, n):
            for packet in (output(role, "packet", task), output(role, "brief", "b1", "--edition", edition)):
                assert "保留人物" in packet and wanted in packet and hidden not in packet and "后文秘密" not in packet
                assert ("儿童版对白" in packet) == (role == n and edition == "kids")
