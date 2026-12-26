import json
from pathlib import Path

import pytest

from conftest import call, confirm_bindings
from emt.database import Store
from test_translate import put, submit, rows, GOOD_B1


@pytest.fixture
def coordinator(project):
    return Path(project("harness", "create", "demo", "unification", "--id", "u")[1]["created"])


def preview(u, plan):
    (u / "plan.json").write_text(json.dumps(plan), encoding="utf8")
    return call(u, "binding-plan", "plan.json")


def apply(u, token):
    return call(u, "binding-apply", "plan.json", "--confirmed", token)


def test_zero_requires_review_and_started_plan_can_extend(project, coordinator):
    u = coordinator
    assert "翻译前定文审议" in (u / "AGENTS.md").read_text("utf8")
    add = ("loop", "add-blocks", "demo", "--block", "b1")
    assert "binding-plan" in project(*add)[2]
    assert call(u, "status")[1]["binding_review"] == "pending"
    confirm_bindings(u)
    assert project(*add)[0] == 0
    put(u, "term:橋", {"source": "橋", "target": "桥"})
    assert project(*add[:-1], "b2")[0] == 0
    assert apply(u, "bad")[0] != 0


def test_legacy_project(project):
    with Store(project.db()) as store:
        store.conn.execute("DELETE FROM meta WHERE key='binding_review_required'")
    coordinator = Path(project("harness", "create", "demo", "unification", "--id", "u")[1]["created"])
    assert "binding-plan" not in (coordinator / "AGENTS.md").read_text("utf8")
    assert project("harness", "verify", "demo")[0] == 0
    assert call(coordinator, "status")[1]["binding_review"] == "legacy"
    assert project("loop", "add-blocks", "demo", "--block", "b1")[0] == 0


def test_fixed_name_submission_and_preview(project, coordinator):
    u = coordinator
    put(u, "term:列車", {"source": "列車", "target": "火车"})
    plan = call(u, "binding-plan")[1]["template"]
    assert preview(u, {})[0] != 0
    assert preview(u, plan)[0] != 0
    choice = plan["term:列車"]
    choice.update(decision="bind", text="列车", variants=["橋"], exclude=["2:0"])
    review = preview(u, plan)[1]
    assert review["blocks"] == ["b1"]
    assert len(review["candidates"]["term:列車"]["members"]) == 2
    choice.update(variants=[], exclude=[])
    single = preview(u, plan)[1]
    assert apply(u, review["token"])[0] != 0
    assert apply(u, single["token"])[0] == 0
    assert call(u, "reconcile")[0] == 0
    assert call(u, "validate")[0] == 0
    assert call(u, "status")[1]["binding_review"] == "applied"
    add = ("loop", "add-blocks", "demo", "--block")
    assert "首批" in project(*add, "b2")[2]
    assert project(*add, "b1")[0] == 0
    p = Path(project("harness", "create", "demo", "translate", "--id", "p")[1]["created"])
    project("loop", "channel", "demo", "p")
    assert submit(p, rows("b1", {**GOOD_B1, "1:1": "黑色火车"}))[0] != 0
    assert submit(p, rows("b1", GOOD_B1))[0] == 0
    alt = Path(project("harness", "create", "demo", "translate", "--id", "alt")[1]["created"])
    project("loop", "channel", "demo", "alt")
    assert submit(alt, rows("b1", GOOD_B1))[0] == 0
    pb = Path(project("harness", "create", "demo", "review", "--role", "binding", "--id", "pb")[1]["created"])
    f = u / "review.json"
    f.write_text(json.dumps({"blocks": ["b1"], "core": "channel:p", "alternatives": ["channel:alt"]}), encoding="utf8")
    assert project("review", "init", "demo", "--plan", f)[0] == 0
    packet = call(pb, "packet")[1]
    assert [(r["id"], r["target"]) for r in packet["rows"]] == [("1:1", "列车")]


def test_stale_and_conflicts(project, coordinator):
    u = coordinator
    confirm_bindings(u)
    for word in ["橋", "三つの橋"]:
        put(u, "term:" + word, {"source": word, "target": word})
    assert call(u, "status")[1]["binding_review"] == "pending"
    plan = call(u, "binding-plan")[1]["template"]
    for c in plan.values():
        c["decision"] = "bind"
    plan["term:橋"]["variants"] = ["三つの橋"]
    assert "冲突" in preview(u, plan)[1]


def test_reconsider_before_first_batch(project, coordinator):
    u = coordinator
    put(u, "term:橋", {"source": "橋", "target": "桥"})
    plan = call(u, "binding-plan")[1]["template"]
    for decision in ("bind", "keep"):
        plan["term:橋"]["decision"] = decision
        review = preview(u, plan)[1]
        assert apply(u, review["token"])[0] == 0
        assert call(u, "reconcile")[0] == 0
        assert call(u, "status")[1]["entries"]["rule"] == int(decision == "bind")
