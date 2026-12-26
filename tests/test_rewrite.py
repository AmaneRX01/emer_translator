import json
import re

import pytest

from conftest import confirm_bindings, edit_row, launch, launch_process
from test_translate import put, submit as submit_translation, rows as translation


def run_compose(directory, *args):
    code, out, err = launch(directory, *args)
    return code, out or err


def packet_signature(text):
    return re.search(r"^输入摘要：(\w+)$", text, re.MULTILINE)[1]


def normalize_output(text):
    return re.search(r"^交稿文件：(\S+)$", text, re.MULTILINE)[1]


@pytest.fixture
def rewrite(project, tmp_path):
    base = project.root / "harnesses" / "demo"
    assert project("harness", "create", "demo", "unification", "--id", "u")[0] == 0
    u = base / "stage-4-unification" / "harness-u"
    put(u, "term:橋", {"source": "橋", "target": "桥"})
    put(u, "rule:crossing", {"id": "crossing", "type": "concept_consistency", "scope": "遇到过桥的文句",
                             "status": "adopted", "note": "保持行走方向", "concept": "过桥", "variants": ["橋を渡る"],
                             "refs": ["1:0"], "sources": [], "visibility": {"spoiler_free": True},
                             "applies_to": {"rows": ["1:0"]}})
    put(u, "rule:bridge", {"id": "bridge", "type": "exact_repetition", "scope": "桥的称呼",
                           "status": "adopted", "note": "沿用桥的称呼", "refs": ["2:0"], "sources": [],
                           "visibility": {"spoiler_free": True},
                           "members": [{"id": "1:0", "quote": "橋"}, {"id": "2:0", "quote": "三つの橋"}],
                           "target": {"status": "binding", "text": "桥"}})
    for b, r in (("b1", "1:0"), ("b2", "2:0")):
        put(u, f"synopsis:{b}", {"summary": f"{b} 梗概", "refs": [r], "sources": []})
    assert project("knowledge", "check", "demo")[0] == 0
    confirm_bindings(u)
    plan = tmp_path / "loop.json"
    plan.write_text(json.dumps({"knowledge": "v1", "tasks": [{"id": "t1", "block": "b1"}]}), encoding="utf-8")
    project("loop", "init", "demo", "--plan", plan)
    project("harness", "create", "demo", "translate", "--id", "p1")
    project("loop", "channel", "demo", "p1")
    p1 = base / "stage-5-translate" / "harness-p1"
    assert submit_translation(p1, translation("b1", {"1:0": "过桥", "1:1": "黑色列车\n第二行"}))[0] == 0
    for role, hid in (("rewrite", "w1"), ("normalize", "n1")):
        code, _, err = project("harness", "create", "demo", "compose", "--role", role, "--id", hid)
        assert code == 0, err
    rplan = tmp_path / "rewrite.json"
    rplan.write_text(json.dumps({"knowledge": "v1", "source_stage": "translate",
                                 "channels": [{"id": "a", "sources": ["p1"], "rewrite": "w1", "normalize": "n1"}],
                                 "tasks": [{"id": "a.b1", "channel": "a", "block": "b1"}]}), encoding="utf-8")
    code, _, err = project("rewrite", "init", "demo", "--plan", rplan)
    assert code == 0, err
    return {"project": project, "w": base / "stage-6-compose" / "harness-w1", "n": base / "stage-6-compose" / "harness-n1"}


def test_role_launchers(rewrite):
    w, n = rewrite["w"], rewrite["n"]
    assert (w / "compose.py").is_file() and (n / "normalize.py").is_file()
    assert "emt-compose-rewrite" in str(list((w / ".claude" / "skills").iterdir())[0])
    assert "compose" in (w / "AGENTS.md").read_text(encoding="utf-8")
    u = rewrite["project"].root / "harnesses" / "demo" / "stage-4-unification" / "harness-u"
    put(u, "world:train", {"title": "列车", "body": "三节车厢", "visibility": {"spoiler_free": True}})
    put(u, "world:later", {"title": "终点", "body": "站名", "visibility": {"reveal_after": "b2"}})
    for directory in (w, n):
        assert run_compose(directory, "world", "a.b1") == (0, "# 共享设定 · b1\n\n## 列车 [train]\n\n三节车厢\n")
        assert run_compose(directory, "world", "b2")[0] == 2
        assert launch_process(directory, "status")[:2] == (0, "a.b1 | b1 | pending\n")
        code, out, err = launch_process(directory, "packet", "a.b1", "--json")
        assert code == 2 and not out and "--json" in err
        for args in (("status",), ("brief",), ("world", "a.b1"), ("submit", "a.b1", "draft.txt")):
            code, out, err = launch(directory, *args, "--json")
            assert code == 2 and not out and "--json" in err
        for command in ("status", "brief", "world", "packet", "submit"):
            assert "--json" not in launch(directory, command, "--help")[1]
    assert rewrite["project"]("harness", "create", "demo", "compose", "--id", "x")[0] == 2  # role required


def test_compose_then_normalize(rewrite, tmp_path):
    w, n, project = rewrite["w"], rewrite["n"], rewrite["project"]
    assert run_compose(w, "status") == (0, "a.b1 | b1 | pending\n")
    code, packet = run_compose(w, "packet", "a.b1")
    assert code == 0 and packet.startswith("# 重写任务 a.b1（剧情块 b1）\n")
    assert "## 初翻来源 · p1\n\nミナ：过桥\n\n黑色列车\n第二行\n" in packet  # 003 is a blank nameplate
    assert "# 用语\n\n橋 | 桥" in packet and "交稿文件：draft/a.b1.txt" in packet
    assert "# 上次重写稿" not in packet
    assert "还没有重写稿" in run_compose(n, "packet", "a.b1")[1]
    (w / "d.txt").write_text("米娜走过桥。黑色列车来了。", encoding="utf-8")
    assert run_compose(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(packet)) == (0, "已入库 a.b1\n")
    assert run_compose(n, "status") == (0, "a.b1 | b1 | draft\n")
    code, npacket = run_compose(n, "packet", "a.b1")
    assert code == 0 and npacket.startswith("# 规范化任务 a.b1（剧情块 b1）\n")
    assert "# 重写稿\n\n米娜走过桥。黑色列车来了。" in npacket
    assert "### 原文消息 1:0 | text | ミナ" in npacket and "\n橋を渡る\n" in npacket
    assert "\n黒い列車\n二行目\n" in npacket
    assert '适用行：1:0' in npacket and '变体：橋を渡る' in npacket and '[' not in npacket.split('# 逐条日文原文')[0]
    assert '定文（1:0）：桥' in npacket and '相关原文：1:0「橋」' in npacket
    assert not any(word in npacket for word in ("依据消息", "关联原文", "三つの橋", "2:0", "source_signature", "input_signature"))
    assert "定文要求：落实适用的定文" in npacket
    output = normalize_output(npacket)
    assert output.startswith("novel/") and f"交稿命令：python ./normalize.py submit a.b1 {output}" in npacket
    (n / output).write_text(json.dumps({"rows": [{"id": "1:0", "target": "米娜走过桥。"}]}), encoding="utf-8")
    code, reply = run_compose(n, "submit", "a.b1", output)
    assert code == 1 and reply.startswith("未入库 a.b1") and "1:1: 缺少译文" in reply
    items = [{"id": rid, "target": body}
             for rid, body in (("1:0", "米娜走过桥。"), ("1:1", "黑色列车\n来了"))]
    (n / output).write_text(json.dumps({"rows": items}), encoding="utf-8")
    assert run_compose(n, "submit", "a.b1", output) == (0, "已入库 a.b1\n")
    assert run_compose(n, "submit", "a.b1", output) == (0, "已入库 a.b1\n")
    assert project("rewrite", "check", "demo")[0] == 0
    (w / "d.txt").write_text("米娜过了桥。", encoding="utf-8")
    code, packet = run_compose(w, "packet", "a.b1")
    assert code == 0 and "# 上次重写稿\n\n米娜走过桥。" in packet
    assert run_compose(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(packet))[0] == 0
    assert "本次材料已更新" in run_compose(n, "submit", "a.b1", output)[1]
    assert run_compose(n, "status") == (0, "a.b1 | b1 | stale\n")
    assert project("rewrite", "check", "demo")[0] == 1


def test_progress_reads_submissions_and_verify_checks_upstream(rewrite):
    w, project = rewrite["w"], rewrite["project"]
    code, packet = run_compose(w, "packet", "a.b1")
    assert code == 0
    (w / "d.txt").write_text("他过了桥。", encoding="utf-8")
    assert run_compose(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(packet))[0] == 0
    edit_row(project.db(), "1:0", text="橋を渡った")
    assert run_compose(w, "status") == (0, "a.b1 | b1 | draft\n")
    assert run_compose(w, "status", "--verify") == (0, "a.b1 | b1 | stale\n")
    assert project("rewrite", "status", "demo")[1]["tasks"][0]["state"] == "draft"
    assert project("rewrite", "status", "demo", "--verify")[1]["tasks"][0]["state"] == "stale"
    assert project("rewrite", "check", "demo")[:2] == (1, {"complete": False, "pending": ["a.b1: stale"]})


def test_channels_cannot_share_a_normalize_harness(rewrite, tmp_path):
    project = rewrite["project"]
    assert project("harness", "create", "demo", "compose", "--role", "normalize", "--id", "n2")[0] == 0
    plan = tmp_path / "shared.json"
    for second in ({"normalize": "n1"}, {"normalize": "n2", "assignments": {"b1": {"normalize": "n1"}}}):
        plan.write_text(json.dumps({"channels": [{"id": "a", "sources": ["p1"], "rewrite": "w1", "normalize": "n1"},
                                                 {"id": "b", "sources": ["p1"], "rewrite": "w1", **second}],
                                    "tasks": "auto", "blocks": ["b1"]}), encoding="utf-8")
        code, _, err = project("rewrite", "init", "demo", "--plan", plan)
        assert code == 2 and "共用规范化 harness n1" in err, err
    plan.write_text(json.dumps({"channels": [{"id": "a", "sources": ["p1"], "rewrite": "w1", "normalize": "n1"},
                                             {"id": "b", "sources": ["p1"], "rewrite": "w1", "normalize": "n2"}],
                                "tasks": "auto", "blocks": ["b1"]}), encoding="utf-8")
    assert project("rewrite", "init", "demo", "--plan", plan)[0] == 0


def test_normalize_submit_takes_no_rewrite_signature(rewrite):
    w, n = rewrite["w"], rewrite["n"]
    code, _, err = launch(n, "submit", "a.b1", "x.json", "--expected-inputs", "x")
    assert code == 2 and "--expected-inputs" in err
    assert "--expected-inputs" in launch(w, "submit", "--help")[1]


def test_normalize_requires_its_dispatch_receipt(rewrite):
    w, n, project = rewrite["w"], rewrite["n"], rewrite["project"]
    (w / "draft.txt").write_text("他走过桥。列车来了。", encoding="utf-8")
    signature = packet_signature(run_compose(w, "packet", "a.b1")[1])
    assert run_compose(w, "submit", "a.b1", "draft.txt", "--expected-inputs", signature)[0] == 0
    first = normalize_output(launch_process(n, "packet", "a.b1")[1])
    second = normalize_output(launch_process(n, "packet", "a.b1")[1])
    assert first != second
    old_rows = [{"id": "1:0", "target": "他走过桥。"}, {"id": "1:1", "target": "列车来了。"}]
    (n / first).write_text(json.dumps({"rows": old_rows}), encoding="utf-8")
    newer = [{**old_rows[0], "target": "他穿过桥。"}, old_rows[1]]
    (n / second).write_text(json.dumps({"rows": newer}), encoding="utf-8")
    assert launch_process(n, "submit", "a.b1", second)[0] == 0
    assert launch_process(n, "submit", "a.b1", first)[0] == 2
    receipt = project.db().parent / "normalize-dispatch" / "n1" / (n / first).name
    signatures = json.loads(receipt.read_bytes())["rows"]
    unsent = n / "novel" / "a.b1.json"
    unsent.write_text(json.dumps({"rows": [{**row, **signatures[row["id"]]} for row in old_rows]}), encoding="utf-8")
    assert launch_process(n, "submit", "a.b1", "novel/a.b1.json")[0] == 2
