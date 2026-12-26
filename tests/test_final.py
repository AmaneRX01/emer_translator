import json
from pathlib import Path

import pytest

from conftest import confirm_bindings, call as run, launch
from test_translate import put, submit as submit_translation, rows as translation


def send(d, data, *args):
    (d / "x.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return run(d, "submit", *args, "x.json")


@pytest.fixture
def final_plan(project, tmp_path):
    base = project.root / "harnesses" / "demo"
    project("harness", "create", "demo", "unification", "--id", "u")
    u = base / "stage-4-unification" / "harness-u"
    for b, r in (("b1", "1:0"), ("b2", "2:0")):
        put(u, f"synopsis:{b}", {"summary": f"{b} 的项目梗概", "refs": [r], "sources": []})
    project("knowledge", "check", "demo")
    confirm_bindings(u)
    plan = tmp_path / "loop.json"
    plan.write_text(json.dumps({"knowledge": "v1", "tasks": "all"}), encoding="utf-8")
    project("loop", "init", "demo", "--plan", plan)
    texts = {"pa": ({"1:0": "过桥", "1:1": "黑色列车\n第二行"}, {"2:0": "三座桥"}),
             "pb": ({"1:0": "走过桥", "1:1": "黑色的列车\n第二行"}, {"2:0": "三座桥梁"})}
    for hid, (b1, b2) in texts.items():
        project("harness", "create", "demo", "translate", "--id", hid)
        project("loop", "channel", "demo", hid)
        d = base / "stage-5-translate" / f"harness-{hid}"
        assert submit_translation(d, translation("b1", b1))[0] == 0
        assert submit_translation(d, translation("b2", b2))[0] == 0
    fplan = tmp_path / "final.json"
    fplan.write_text(json.dumps({"knowledge": "v1", "blocks": "all", "core": "channel:pa", "alternatives": ["channel:pb"],
                                 "overrides": {"b2": "channel:pb"}}), encoding="utf-8")
    assert project("review", "init", "demo", "--plan", fplan)[0] == 0
    return project


@pytest.fixture
def final(final_plan):
    project = final_plan
    base = project.root / "harnesses" / "demo"
    roles = {}
    for role in ("cross", "semantic", "structure", "reader", "synopsis"):
        code, _, err = project("harness", "create", "demo", "review", "--role", role, "--id", f"f-{role}")
        assert code == 0, err
        roles[role] = base / "stage-7-review" / f"harness-f-{role}"
    return {"project": project, **roles}


def test_marks_and_decisions(final, tmp_path):
    project = final["project"]
    # Class 2 and 3: audits against the Japanese; b2 is reviewed on its override track.
    packet = run(final["semantic"], "packet", "b2")[1]
    assert packet["rows"][0]["text"] == "三座桥梁"
    s = run(final["structure"], "packet", "b1")[1]
    assert s["rows"][1]["source_lines"] == 2 and s["rows"][1]["text_lines"] == 2
    for role in ("semantic", "structure"):
        assert send(final[role], {"block": "b1", "rows": [{"id": "1:0", "color": "green", "reason": "成立"},
                                                         {"id": "1:1", "color": "green", "reason": "成立"}]})[0] == 0
        assert send(final[role], {"block": "b2", "rows": [{"id": "2:0", "color": "yellow" if role == "semantic" else "green",
                                                         "reason": "数字"}]})[0] == 0
    code, reply = send(final["semantic"], {"block": "b1", "rows": [{"id": "1:0", "color": "blue", "reason": "x"}]})
    assert code == 1
    # Class 1: Chinese versions compared.
    assert send(final["cross"], {"block": "b1", "rows": [
        {"id": "1:0", "alternative": "channel:pb", "color": "green", "reason": "同义"},
        {"id": "1:1", "alternative": "channel:pb", "color": "yellow", "reason": "多“的”"}]})[0] == 0
    # Class 4: a Chinese-only reader, in order, then the synopsis comparison.
    reader = final["reader"]
    assert "只能按顺序往后读" in run(reader, "read", "b2")[1]
    page = run(reader, "read")[1]
    assert page["block"] == "b1" and page["rows"][0] == {"id": "1:0", "speaker": "ミナ", "text": "过桥"}
    (reader / "s.txt").write_text("米娜过桥。", encoding="utf-8")
    assert run(reader, "submit", "b1", "s.txt")[0] == 0
    assert "还没有阅读者梗概" in run(final["synopsis"], "packet", "b2")[1]
    sp = run(final["synopsis"], "packet", "b1")[1]
    assert sp["project_synopsis"] == "b1 的项目梗概" and sp["reader_synopses"][0] == "米娜过桥。"
    code, err = send(final["synopsis"], {"block": "b1", "color": "green", "reason": "一致"})
    assert code == 2 and "packet 给出的交稿文件" in err
    (final["synopsis"] / sp["reply_file"]).write_text(json.dumps({"block": "b2", "color": "green", "reason": "一致"}),
                                                      encoding="utf-8")
    code, err = run(final["synopsis"], "submit", sp["reply_file"])
    assert code == 2 and "为 b1 领取" in err
    (final["synopsis"] / sp["reply_file"]).write_text(json.dumps({"block": "b1", "color": "green", "reason": "一致"}),
                                                      encoding="utf-8")
    assert run(final["synopsis"], "submit", sp["reply_file"])[0] == 0

    # One decision: accept the double-green rows without class-1 doubts, decide the rest.
    # 1:1 has a class-1 yellow and 2:0 a semantic yellow: those two are left for the user.
    status = project("review", "status", "demo")[1]["blocks"]
    assert [(b["block"], b["open"]) for b in status] == [("b1", 1), ("b2", 1)]
    out = project("review", "accept", "demo")[1]
    assert out == {"accepted": 1, "left_for_user": 2}
    assert project("review", "check", "demo")[0] == 1
    view = project("review", "speaker", "demo", "001")[1]["rows"]
    assert view[0]["id"] == "1:0" and view[0]["decided"] and {m["class"] for m in view[0]["marks"]} >= {"semantic", "structure"}
    assert project("review", "set", "demo", "1:1", "--use", "channel:pb")[0] == 0
    assert project("review", "set", "demo", "2:0", "--text", "三座桥梁啊")[0] == 0
    assert project("review", "check", "demo")[0] == 0
    current=project("end","show","demo")[1]
    assert current["consistent"] and current["ready"]==3
    assert project("end","set","demo","1:0","--text","走过了桥")[0]==0
    assert project("end","show","demo")[1]["rows"][0]["text"]=="走过了桥"
    out=tmp_path/"out.json"
    assert project("end","export","demo","--out",out)[0]==0
    assert json.loads(out.read_text(encoding="utf-8"))[0]=={"id":"1:0","target":"走过了桥"}


def test_reader_submits_in_order(final):
    reader = final["reader"]
    (reader / "s.txt").write_text("三座桥。", encoding="utf-8")
    code, err = run(reader, "submit", "b2", "s.txt")
    assert code == 2 and "只能按顺序提交" in err and "b1" in err
    assert "还没有阅读者梗概" in run(final["synopsis"], "packet", "b2")[1]
    assert run(reader, "submit", "b1", "s.txt")[0] == 0 and run(reader, "submit", "b2", "s.txt")[0] == 0
    assert run(reader, "submit", "b1", "s.txt")[0] == 0  # rewriting an earlier synopsis stays allowed


def test_reader_handoff_and_resumable_synopsis_queue(final):
    from emt.database import Store

    reader, diff, project = final["reader"], final["synopsis"], final["project"]
    assert run(reader, "handoff")[1] == {"remaining": ["b1", "b2"], "handoff": None}
    queue = run(diff, "packet")[1]
    assert queue["waiting"] == {"b1": ["reader"], "b2": ["reader"]} and not queue["complete"]
    (reader / "s.txt").write_text("读者梗概", encoding="utf-8")
    assert "handoff" not in run(reader, "submit", "b1", "s.txt")[1]
    packet = run(diff, "packet")[1]
    assert packet["block"] == "b1"
    result = {"block": "b1", "color": "yellow", "reason": "有一处差异"}
    (diff / packet["reply_file"]).write_text(json.dumps(result), encoding="utf-8")
    assert run(diff, "submit", packet["reply_file"])[0] == 0
    assert run(diff, "submit", packet["reply_file"])[0] == 0
    assert run(diff, "status")[1]["compared"] == ["b1"]

    # Submissions only point at the handoff command; the destination is given by that command alone.
    code, out, _ = launch(reader, "submit", "b2", "s.txt")
    assert code == 0 and "handoff" in out and str(diff) not in out
    handoff = run(reader, "handoff")[1]["handoff"]
    assert handoff["targets"] == [{"harness": "f-synopsis", "directory": str(diff)}]
    assert handoff["command"] == "python ./synopsis-diff.py packet"
    assert run(reader, "plan")[1]["complete"] and "handoff" not in run(reader, "plan")[1]
    code, out, _ = launch(reader, "handoff")
    assert code == 0 and f"比对目录：{diff}" in out and "开工命令：python ./synopsis-diff.py packet" in out
    second = run(diff, "packet")[1]
    assert second["block"] == "b2"
    (diff / second["reply_file"]).write_text(json.dumps({**result, "block": "b2"}), encoding="utf-8")
    assert run(diff, "submit", second["reply_file"])[0] == 0
    assert run(diff, "packet")[1]["complete"]

    u = reader.parents[1] / "stage-4-unification" / "harness-u"
    put(u, "synopsis:b1", {"summary": "新的项目梗概", "refs": ["1:0"], "sources": []})
    assert run(diff, "status")[1]["ready"] == ["b1"]
    assert run(diff, "submit", packet["reply_file"])[0] == 2
    assert run(diff, "packet")[1]["project_synopsis"] == "新的项目梗概"
    (reader / "s.txt").write_text("修订的读者梗概", encoding="utf-8")
    assert run(reader, "submit", "b2", "s.txt")[0] == 0
    assert run(diff, "submit", second["reply_file"])[0] == 2
    with Store(project.db()) as store:
        store.put_knowledge("synopsis:b1", None, deleted=True)
    queue = run(diff, "status")[1]
    assert queue["waiting"] == {"b1": ["project"]} and queue["next"] == "b2"
    assert run(diff, "packet", "b1")[0] == run(diff, "submit", packet["reply_file"])[0] == 2
    assert project("harness", "disable", "demo", "f-synopsis")[0] == 0
    target = run(reader, "handoff")[1]["handoff"]
    assert not target["targets"] and "harness create demo review --role synopsis" in target["create_command"]


def test_review_readers_share_one_harness_and_read_each_block_once(final_plan):
    from conftest import edit_source

    project = final_plan
    third = {"id": "b3", "order": 3, "route": "right", "visible": ["b1"]}
    merge = {"id": "b4", "order": 4, "route": "join", "visible": ["b1", "b2", "b3"]}
    edit_source(project.db(), [
        {"kind": "block", "op": "add", "id": b["id"], "data": b} for b in (third, merge)
    ] + [
        {"op": "add", "id": rid, "block": bid, "data": {"id": rid, "type": "text", "speaker_id": None, "text": text}}
        for rid, bid, text in (("3:0", "b3", "右の道"), ("4:0", "b4", "合流"))
    ])
    assert project("review", "add-blocks", "demo", "--block", "b4")[0] == 0
    code, blocked, _ = project("review", "readers", "demo", "--create")
    assert code == 1 and blocked["problems"] == ["b4 的审阅范围缺少可见前文：b3"]
    assert project("review", "add-blocks", "demo", "--block", "b3")[0] == 0

    worker = project.root / "harnesses" / "demo" / "stage-5-translate" / "harness-pa"
    assert project("loop", "add-blocks", "demo", "--block", "b3", "--block", "b4")[0] == 0
    assert submit_translation(worker, translation("b3", {"3:0": "向右"}))[0] == 0
    assert submit_translation(worker, translation("b4", {"4:0": "汇合"}))[0] == 0

    code, preview, _ = project("review", "readers", "demo")
    assert code == 0 and [p["blocks"] for p in preview["paths"]] == [["b1"], ["b2"], ["b3"], ["b4"]]
    assert preview["harness"] is None
    assert [p["waiting_for"] for p in preview["paths"]] == [[], ["b1"], ["b1"], ["b1", "b2", "b3"]]
    create = ("review", "readers", "demo", "--create", "--runner", "codex")
    code, created, _ = project(*create)
    assert code == 0 and created["paths"] == preview["paths"]
    directory = Path(created["harness"]["directory"])
    intro, left, right, join = [p["id"] for p in created["paths"]]
    assert list(directory.parent.glob("harness-*")) == [directory]
    instructions = (directory / "AGENTS.md").read_text(encoding="utf-8")
    assert "具有独立上下文的子 Agent" in instructions and "context <next块> --path" in instructions
    assert run(directory, "plan")[1]["paths"] == created["paths"]
    assert run(directory, "read", "--path", intro)[1]["block"] == "b1"
    assert run(directory, "read", "--path", left)[0] == 2
    assert run(directory, "read", "b3", "--path", left)[0] == run(directory, "brief", "b2", "--path", right)[0] == 2
    assert project(*create)[1] == created

    def summarize(bid, path, summary):
        filename = f"{bid}.txt"
        (directory / filename).write_text(summary, encoding="utf-8")
        assert run(directory, "submit", bid, filename, "--path", path)[0] == 0

    summarize("b1", intro, "过桥。")
    assert run(directory, "read", "--path", intro) == (0, {"done": True, "complete": False})
    assert run(directory, "read", "b1", "--path", intro)[1] == {"block": "b1", "already_read": True, "summary": "过桥。"}
    for bid, path in (("b2", left), ("b3", right)):
        assert run(directory, "context", bid, "--path", path)[1] == {
            "block": bid, "summaries": [{"block": "b1", "summary": "过桥。"}], "missing": [],
        }
        packet = run(directory, "read", "--path", path)[1]
        assert packet["block"] == bid and "context" not in packet
    summarize("b2", left, "走左边。")
    assert run(directory, "read", "--path", join)[0] == 2
    assert run(directory, "context", "b3", "--path", right)[1]["summaries"] == [{"block": "b1", "summary": "过桥。"}]
    summarize("b3", right, "走右边。")
    assert launch(directory, "context", "b4", "--path", join, "--since", "b3")[1].strip() == "b2 | 走左边。"
    assert launch(directory, "context", "b3", "--path", right, "--since", "b2")[0] == 2
    assert "b3 | 走右边。" in launch(directory, "context", "b4", "--path", join, "--all")[1]
    assert run(directory, "context", "b4", "--path", join)[1]["summaries"] == [
        {"block": "b1", "summary": "过桥。"}, {"block": "b2", "summary": "走左边。"}, {"block": "b3", "summary": "走右边。"},
    ]
    code, packet = run(directory, "read", "--path", join)
    assert code == 0 and packet["block"] == "b4"
    assert "context" not in packet and packet["rows"][0]["text"] == "汇合"
    edit_source(project.db(), [{"kind": "block", "op": "replace", "id": "b4", "data": {**merge, "visible": ["b1", "b3"]}}])
    assert run(directory, "read", "--path", join)[0] == 2
    paths = project(*create)[1]["paths"]
    assert [(p["blocks"], p["next"], p["remaining"]) for p in paths] == [
        (["b1"], None, 0), (["b2"], None, 0), (["b3", "b4"], "b4", 1),
    ]
    assert [s["block"] for s in run(directory, "context", "b4", "--path", paths[-1]["id"])[1]["summaries"]] == ["b1", "b3"]


def test_review_roles_print_text_without_hashes(final):
    import re

    project = final["project"]
    assert project("harness", "create", "demo", "review", "--role", "binding", "--id", "f-binding")[0] == 0
    binding = final["reader"].parent / "harness-f-binding"
    reader, diff = final["reader"], final["synopsis"]
    for bid in ("b1", "b2"):
        (reader / f"{bid}.txt").write_text(f"{bid} 读者梗概", encoding="utf-8")
    outputs = {}
    for directory, *argv in ((binding, "packet"), (final["cross"], "packet", "b1"), (final["semantic"], "status"),
                             (final["semantic"], "packet", "b1"), (final["structure"], "packet", "b1"),
                             (reader, "plan"), (reader, "read"), (reader, "submit", "b1", "b1.txt"),
                             (reader, "submit", "b2", "b2.txt"), (reader, "handoff"), (diff, "status"), (diff, "packet")):
        code, out, err = launch(directory, *argv)
        assert code == 0, err
        assert not out.lstrip().startswith(("{", "[")) and not re.search(r"[0-9a-f]{12,}", out), out
        outputs[(directory.name, *argv)] = out
    assert "## 1:1 | 原文 2 行，译文 2 行" in outputs[(final["structure"].name, "packet", "b1")]
    assert "交稿命令：python ./crosscheck.py submit <文件>" in outputs[(final["cross"].name, "packet", "b1")]
    assert "还剩 1 块" in outputs[(reader.name, "submit", "b1", "b1.txt")]
    assert outputs[(reader.name, "plan")].splitlines()[0].startswith("path-b1 | 块 b1 b2 | 下一块 b1")
    assert "交稿文件：synopsis/0001.json" in outputs[(diff.name, "packet")]
    code, _, err = launch(final["cross"], "packet", "b1", "--json")
    assert code == 2 and "--json" in err
