import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

import yaml

from conftest import edit_row, launch, launch_process
from test_translate import loop, run, work  # noqa: F401
from test_rewrite import rewrite, normalize_output, packet_signature, run_compose  # noqa: F401
from test_ui_server import call
from emt.translation_terms import Glossary, MARKER


ENTRIES = [{"source": "橋", "alias": "通路", "target": "桥"},
           {"source": "列車", "alias": "载具", "target": "列车"}]


def save(api_url, entries):
    url = api_url + "p/demo/w/translation-terms"
    current = call(url)[1]
    result = call(url, {"expected": current["token"], "entries": entries})
    assert result[0] == 200, result
    return current


def vocabulary(packet):
    return dict(re.findall(r"^(⟦EMT-[^⟧]+⟧) → (⟦EMT-[^⟧]+⟧)$", packet["packet"], re.MULTILINE))


def deliver(directory, packet, texts):
    path = directory / packet["reply_file"]
    path.write_text(json.dumps({"rows": [{"id": rid, "target": target} for rid, target in texts.items()]}), encoding="utf8")
    return work(directory, "submit", packet["reply_file"])


def test_a_large_table_is_saved_in_one_request(project, api_url):
    entries = [{"source": f"語{i:04d}", "alias": f"言い換え{i:04d}", "target": f"译词{i:04d}"} for i in range(3000)]
    save(api_url, entries)
    assert call(api_url + "p/demo/w/translation-terms")[1]["entries"] == entries


def test_shared_yaml_across_projects_and_languages(project, api_url):
    assert project("project", "init", "other")[0] == 0
    assert project("project", "init", "english", "--source-language", "en")[0] == 0
    path = project.root / "config" / "translation-terms.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump({"ja": {"zh-Hans": ENTRIES[:1]}}, allow_unicode=True), encoding="utf8")
    urls = {p: f"{api_url}p/{p}/w/translation-terms" for p in ("demo", "other", "english")}
    _, seed, headers = call(urls["other"])
    assert seed["entries"] and seed["entries"] == call(urls["demo"])[1]["entries"]
    _, en, _ = call(urls["english"])
    assert not en["entries"]
    en_terms = [{"source": "dammit", "alias": "an exclamation", "target": "可恶"}]
    with ThreadPoolExecutor(max_workers=2) as workers:
        ja_write = workers.submit(call, urls["demo"], {"entries": ENTRIES, "expected": seed["token"]})
        en_write = workers.submit(call, urls["english"], {"entries": en_terms, "expected": en["token"]})
        assert ja_write.result(timeout=15)[0] == en_write.result(timeout=15)[0] == 200
    assert call(urls["other"], headers={"If-None-Match": headers["ETag"]})[1]["entries"] == ENTRIES
    assert call(urls["other"], {"entries": [], "expected": seed["token"]})[0] == 409
    assert yaml.safe_load(path.read_text(encoding="utf8")) == {"ja": {"zh-Hans": ENTRIES}, "en": {"zh-Hans": en_terms}}


def test_yaml_reload_and_dispatched_markers(loop, api_url):
    channel, project = loop["p1"], loop["project"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert project("harness", "term-substitution", "demo", "p1", "on")[0] == 0
    assert project("project", "init", "other")[0] == 0
    path = project.root / "config" / "translation-terms.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump({"ja": {"zh-Hans": ENTRIES}}, allow_unicode=True), encoding="utf8")
    old = work(channel, "dispatch")[1]
    bridge, train = vocabulary(old).values()
    shared = [{**ENTRIES[0], "alias": "渡河点"}]
    path.write_text(yaml.safe_dump({"ja": {"zh-Hans": shared}}, allow_unicode=True), encoding="utf8")
    result = launch_process(channel, "block", "b1")
    assert result[0] == 0 and "渡河点" in result[1] and "载具" not in result[1]
    # The earlier dispatch is restored from its own receipt, not from the edited table.
    assert deliver(channel, old, {"1:0": f"经过{bridge}的列车", "1:1": train})[1]["changed"] == 2
    other = project("source", "translation-terms", "other")[1]
    assert other["entries"] == shared
    invalid = "ja: {}\nja: {}\n"
    path.write_text(invalid, encoding="utf8")
    url = api_url + "p/other/w/translation-terms"
    code, error, _ = call(url, {"expected": other["token"], "entries": []})
    assert code == 400 and "重复键" in error["error"]
    assert path.read_text(encoding="utf8") == invalid


def test_linked_project_reads_opening_workspaces_table(project, tmp_path):
    physical = tmp_path / "other-workspace" / "projects" / "outside"
    physical.parent.mkdir(parents=True)
    project.layout.project("demo").rename(physical)
    link = project.layout.project("linked")
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/j", str(link), str(physical)], check=True, capture_output=True, timeout=10)
    else:
        link.symlink_to(physical, target_is_directory=True)
    try:
        code, initial, _ = project("source", "translation-terms", "linked")
        assert code == 0
        entries = tmp_path / "entries.json"
        entries.write_text(json.dumps(ENTRIES), encoding="utf8")
        code, saved, _ = project("source", "translation-terms", "linked", "--file", entries, "--expected", initial["token"])
        assert code == 0 and saved["entries"] == ENTRIES
        assert (project.root / "config" / "translation-terms.yaml").is_file()
        assert not (physical.parents[1] / "config" / "translation-terms.yaml").exists()
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


def test_choose_shared_yaml_and_reload_external_edits(loop, api_url, tmp_path):
    project = loop["project"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert project("harness", "term-substitution", "demo", "p1", "on")[0] == 0
    url = api_url + "p/demo/w/translation-terms"
    loc = url + "/location"
    initial = call(loc)[1]
    default = project.root / "config" / "translation-terms.yaml"
    external = tmp_path / "external words.yml"
    table = yaml.safe_dump({"ja": {"zh-Hans": ENTRIES}}, allow_unicode=True)
    default.parent.mkdir(exist_ok=True)
    default.write_text(table, encoding="utf8")
    external.write_text(table, encoding="utf8")
    old = call(url)[1]
    assert initial["path"] == initial["default_path"] == str(default)
    select = {"expected": initial["path"], "path": str(external)}
    assert call(loc, select)[1]["path"] == str(external)
    assert call(loc, select)[0] == 409
    assert call(url, {"expected": old["token"], "entries": []})[0] == 409
    code, current, _ = call(url)
    assert code == 200 and current["path"] == str(external)
    assert call(url, {"expected": current["token"], "entries": ENTRIES[:1]})[0] == 200
    assert yaml.safe_load(external.read_bytes())["ja"]["zh-Hans"] == ENTRIES[:1]
    assert default.read_text(encoding="utf8") == table
    _, _, headers = call(url)
    revised = [ENTRIES[0], {**ENTRIES[1], "alias": "铁路载具"}]
    external.write_text(yaml.safe_dump({"ja": {"zh-Hans": revised}}, allow_unicode=True), encoding="utf8")
    assert call(url, headers={"If-None-Match": headers["ETag"]})[1]["entries"] == revised
    block = launch_process(loop["p1"], "block", "b1")
    assert block[0] == 0 and "铁路载具" in block[1], block
    invalid = tmp_path / "invalid.yml"
    invalid.write_text("[broken", encoding="utf8")
    for bad in (invalid, tmp_path / "missing.yml", tmp_path / "terms.txt"):
        assert call(loc, {"expected": str(external), "path": str(bad)})[0] == 400
        assert call(loc)[1]["path"] == str(external)
    external.unlink()
    assert call(url)[0] == 400
    assert call(loc, {"expected": str(external), "path": str(default)})[1]["path"] == str(default)


def test_terms_round_trip_and_conflicts(loop, api_url):
    channel, project = loop["p1"], loop["project"]
    assert project("loop", "channel", "demo", "p1")[0] == 0
    assert project("harness", "term-substitution", "demo", "p1", "on")[0] == 0
    old = save(api_url, ENTRIES)
    url = api_url + "p/demo/w/translation-terms"
    assert call(url, {"expected": old["token"], "entries": []})[0] == 409
    current = call(url)[1]
    assert current["entries"] == ENTRIES
    assert "橋を渡る" in run(loop["u"], "block", "b1")[1]["rows"][0]["text"]
    assert call(url, {"expected": current["token"], "entries": ENTRIES * 2})[0] == 400
    task = work(channel, "dispatch")[1]
    assert "橋" not in task["packet"] and "列車" not in task["packet"] and "列车" not in task["packet"]
    assert "通路" in launch(channel, "search", "通路", "--at", "b1")[1]
    masked = launch(channel, "search", "通路", "--at", "b1", "--limit", "1")[1]
    assert "下一页" not in masked and "橋" not in masked
    block = launch(channel, "block", "b1")[1]
    assert MARKER.findall(block) == list(vocabulary(task))
    bridge, train = vocabulary(task).values()
    assert bridge in task["packet"] and train in task["packet"]
    assert deliver(channel, task, {"1:1": train})[0] != 0
    assert work(channel, "status")[1]["tasks"][0]["missing"] == 2
    targets = {"1:0": f"🙂桥边过{bridge}，通路的列车", "1:1": f"黑色{train}"}
    assert deliver(channel, task, targets)[1]["changed"] == 2
    assert deliver(channel, task, targets)[1]["changed"] == 0
    masked = launch(channel, "search", "通路", "--at", "b2", "--limit", "1", "--page", "2")[1]
    assert "2:0" in masked and "通路" in masked and "橋" not in masked and "下一页" not in masked
    view = call(api_url + "p/demo/block/b1?translations=submitted")[1]
    assert view["rows"][0]["text"] == "橋を渡る"
    candidate = view["rows"][0]["translation"]["candidates"][0]
    assert candidate["body"] == "🙂桥边过桥，通路的列车" and candidate["substitutions"] == [[4, 5]]
    progress = call(api_url + "p/demo/w/loop/translate?progress=1")[1]
    assert [t["marked_channels"] for t in progress["tasks"]] == [["p1"], []]
    assert "列车" not in work(channel, "dispatch", "b2")[1]["packet"]
    save(api_url, [{**ENTRIES[0], "target": "桥梁"}, ENTRIES[1]])
    assert deliver(channel, task, targets)[1]["changed"] == 0
    assert call(api_url + "p/demo/w/loop/translate?progress=1")[1] == progress
    assert work(channel, "status")[1]["tasks"][0]["stale"] == []
    save(api_url, [])
    assert "橋を渡る" in work(channel, "dispatch", "b1")[1]["packet"]


def test_overlaps_repetitions_and_mixed_offsets():
    terms = Glossary([{"source": "A", "alias": "x", "target": "甲"},
                      {"source": "A.", "alias": "x", "target": "乙"}])
    markers, vocab = {}, {}
    row = terms.row({"id": "r", "text": "A.A🙂A", "segments": [
        {"type": "text", "start": 0, "end": 3}, {"type": "text", "start": 3, "end": 5}]}, markers, vocab)
    first, second = vocab
    assert [markers[vocab[key]] for key in vocab] == ["乙", "甲"]
    assert row["text"] == first + second + "🙂" + second
    assert row["segments"][1]["start"] == len(first + second)


def test_opt_in_is_private_to_each_translation_channel(loop, api_url):
    p1, project = loop["p1"], loop["project"]
    assert project("harness", "create", "demo", "translate", "--id", "p2")[0] == 0
    p2 = p1.with_name("harness-p2")
    for hid in ("p1", "p2"):
        assert project("loop", "channel", "demo", hid)[0] == 0
    save(api_url, ENTRIES)
    original = work(p2, "dispatch", "b1")[1]["packet"]
    assert "橋を渡る" in original and "【emt】" not in original
    url = api_url + "p/demo/w/loop/term-substitution"
    assert call(url, {"hid": "p1", "state": "on"})[0] == 200
    assert call(api_url + "p/demo/w/loop/translate?progress=1")[1]["term_channels"] == ["p1"]
    packet = work(p1, "dispatch", "b1")[1]
    vocab = vocabulary(packet)
    assert len(vocab) == 2 and "【emt】" in packet["packet"]
    assert not any(word in packet["packet"] for word in ("还原", "术语替换", "橋", "列車"))
    assert work(p2, "dispatch", "b1")[1]["packet"] == original
    assert "橋を渡る" in launch(p2, "block", "b1")[1]
    assert work(p2, "search", "通路", "--at", "b1")[1]["hits"] == []
    source_bridge = next(iter(vocab))
    bridge, train = vocab.values()
    assert deliver(p1, packet, {"1:0": source_bridge, "1:1": train})[0] != 0
    assert call(url, {"hid": "p1", "state": "off"})[0] == 200
    (project.root / "config" / "translation-terms.yaml").write_text("[bad", encoding="utf8")
    assert work(p1, "dispatch", "b1")[1]["packet"] == original
    iid = work(p1, "ask", "--block", "b1", "--title", source_bridge, "--body", train)[1]["id"]
    board = launch(p2, "board", str(iid))[1]
    assert "橋" in board and "列车" in board and "EMT-" not in board
    assert deliver(p1, packet, {"1:0": bridge + "的列车", "1:1": train + train})[0] == 0
    assert work(p2, "dispatch", "b1")[0] == 0
    edit_row(project.db(), "1:0", text="橋を渡った")
    assert work(p1, "status")[1]["tasks"][0]["state"] == "stale"


def test_rewrite_uses_restored_prose_without_a_term_table(rewrite, api_url):
    w, n, project = rewrite["w"], rewrite["n"], rewrite["project"]
    channel = w.parents[1] / "stage-5-translate" / "harness-p1"
    save(api_url, ENTRIES)
    assert project("harness", "term-substitution", "demo", "p1", "on")[0] == 0
    for hid in ("w1", "n1"):
        assert project("harness", "term-substitution", "demo", hid, "on")[0] != 0
    receipt = work(channel, "dispatch", "b1")[1]
    bridge, train = vocabulary(receipt).values()
    assert deliver(channel, receipt, {"1:0": "过" + bridge, "1:1": "黑色" + train})[0] == 0
    (project.root / "config" / "translation-terms.yaml").write_text("[broken", encoding="utf8")
    packet = run_compose(w, "packet", "a.b1")[1]
    assert "ミナ：过桥\n\n黑色列车" in packet and "EMT-" not in packet
    (w / "d.txt").write_text("过桥。黑色列车。", encoding="utf8")
    assert launch_process(w, "submit", "a.b1", "d.txt", "--expected-inputs", packet_signature(packet))[0] == 0
    packet = run_compose(n, "packet", "a.b1")[1]
    assert "橋を渡る" in packet and "过桥。黑色列车。" in packet and "EMT-" not in packet
    rows = [{"id": rid, "target": body} for rid, body in (("1:0", "过桥。"), ("1:1", "黑色列车。"))]
    output = normalize_output(packet)
    (n / output).write_text(json.dumps({"rows": rows}), encoding="utf8")
    assert run_compose(n, "submit", "a.b1", output)[0] == 0
    assert project("rewrite", "check", "demo")[0] == 0
