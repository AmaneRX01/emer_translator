import json
from pathlib import Path

from conftest import review_before_translation, call
from test_rewrite import normalize_output, packet_signature, run_compose
from test_translate import work, GOOD_B1, rows, submit


def test_three_stages_keep_work_when_extending(project, tmp_path):
    def create(name, hid, *args):
        code, data, err = project("harness", "create", "demo", name, "--id", hid, *args)
        assert code == 0, err
        return Path(data["created"])

    def plan(filename, value):
        path = tmp_path / filename
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    assert list(project("stages")[1])[-3:] == ["translate", "compose", "review"]
    t = create("translate", "t")
    w = create("compose", "w", "--role", "rewrite")
    n = create("compose", "n", "--role", "normalize")
    audit = create("review", "s", "--role", "semantic")
    review_before_translation(project)
    assert project("loop", "add-blocks", "demo", "--block", "b1")[0] == 0
    assert project("loop", "channel", "demo", "t")[0] == 0
    assert submit(t, rows("b1", GOOD_B1))[0] == 0
    config = {"channels": [{"id":"book", "rewrite":"w", "normalize":"n", "sources":["t"]}],
              "tasks":[{"id":"opening", "channel":"book", "block":"b1"}]}
    assert project("rewrite", "init", "demo", "--plan", plan("compose.json", config))[0] == 0
    code, draft = run_compose(w, "packet", "opening")
    assert code == 0, draft
    (w / "draft.txt").write_text("过桥。", encoding="utf-8")
    assert run_compose(w, "submit", "opening", "draft.txt", "--expected-inputs", packet_signature(draft))[0] == 0
    code, normalized = run_compose(n, "packet", "opening")
    assert code == 0, normalized
    payload = [{"id": rid, "target": target} for rid, target in GOOD_B1.items()]
    output = normalize_output(normalized)
    (n / output).write_text(json.dumps({"rows": payload}), encoding="utf-8")
    assert run_compose(n, "submit", "opening", output)[0] == 0
    assert project("review", "init", "demo", "--plan", plan("review.json", {
        "core":"rewrite:book", "alternatives":["channel:t"], "blocks":["b1"]}))[0] == 0
    assert call(audit, "packet", "b1", "--row", "1:0")[1]["rows"][0]["text"] == GOOD_B1["1:0"]
    assert project("review", "confirm", "demo", "--block", "b1", "--row", "1:0")[0] == 0
    for command in ("loop", "rewrite", "review"):
        assert project(command, "add-blocks", "demo", "--block", "b2")[0] == 0
    assert work(t, "status")[1]["current"] == "b2"
    assert run_compose(w, "status") == (0, "opening | b1 | normalized\nbook.b2 | b2 | pending\n")
    assert project("review", "check", "demo", "--block", "b1", "--row", "1:0")[0] == 0
