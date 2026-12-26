import json
from pathlib import Path

from conftest import review_before_translation, edit_row, edit_source, launch
from emt.database import Store
from emt.validation.source import Source
from test_adapt import block, normalize, rewrite
from test_translate import work, run


def text_rows(*texts):
    return [{"rows": [{"type": "text", "speaker_id": None, "text": t} for t in texts]}]


def test_source_changes_never_wedge_on_editions(adapt, source_dir):
    w, n, db = adapt["w"], adapt["n"], adapt["db"]
    rewrite(w, "kids.b1", "ミナは橋を渡った。")
    assert normalize(n, "kids.b1", [{"rows": [{"type": "text", "speaker_id": None, "text": "渡った。", "derived_from": ["1:1"]}]}])[0] == 0
    edit_source(db, [{"id": "1:1", "op": "exclude"}])  # the mapped original row goes
    b2 = json.loads(json.dumps(block(db, "b2")[0]))
    edit_source(db, [{"kind": "block", "op": "replace", "id": "b2", "data": {**b2, "title": "新"}}])  # full validation passes
    with Store(db) as s:  # re-importing the original keeps the edition
        s.replace_source(Source(source_dir))
        assert s.block("b1.kids")["edition"] == "kids"


def test_orders_are_renumbered_and_orphans_pruned(adapt, tmp_path):
    w, n, db, project = adapt["w"], adapt["n"], adapt["db"], adapt["project"]
    for task in ("kids.b1", "kids.b2"):
        rewrite(w, task, "稿")
        assert normalize(n, task, text_rows("一"))[0] == 0
    # A new original block before b1 shifts every rank; normalizing again must not collide.
    edit_source(db, [{"kind": "block", "op": "add", "id": "b0", "data": {"id": "b0", "order": 0, "chapter": "c1", "title": None, "visible": []}},
                     {"op": "add", "id": "0:0", "block": "b0", "data": {"id": "0:0", "type": "text", "speaker_id": None, "text": "序"}}])
    assert project("adapt", "add-blocks", "demo", "--block", "b0")[0] == 0
    rewrite(w, "kids.b0", "序の稿")
    assert normalize(n, "kids.b0", text_rows("序"))[0] == 0
    orders = [block(db, b)[0]["order"] for b in ("b0.kids", "b1.kids", "b2.kids")]
    assert orders == sorted(orders) and len(set(orders)) == 3
    # Merging b1 and b2 into one task leaves their old edition blocks orphaned until pruned.
    adapt["plan"].write_text(json.dumps({"editions": [{"id": "kids", "rewrite": "w", "normalize": "n"}],
                                         "tasks": [{"id": "kids.b0", "edition": "kids", "blocks": ["b0"]},
                                                   {"id": "kids.all", "edition": "kids", "blocks": ["b1", "b2"]}]}), encoding="utf-8")
    assert project("adapt", "init", "demo", "--plan", adapt["plan"])[0] == 0
    assert [b["id"] for b in project("adapt", "status", "demo")[1]["orphans"]] == ["b1.kids", "b2.kids"]
    assert project("adapt", "check", "demo")[0] == 1
    rewrite(w, "kids.all", "まとめ")
    assert normalize(n, "kids.all", text_rows("合"))[1]["blocks"] == ["b1.kids.2"]
    assert project("adapt", "prune", "demo")[1]["excluded"] == ["b1.kids", "b2.kids"]
    assert block(db, "b1.kids")[0] is None and project("adapt", "check", "demo")[0] == 0


def test_editions_keep_their_own_marks_and_horizons(make_adapt):
    editions = [{"id": "kids", "rewrite": "w", "normalize": "n"}, {"id": "lite", "rewrite": "w", "normalize": "n"}]
    adapt = make_adapt(editions, knowledge=False)
    w, n, db, project, plan = adapt["w"], adapt["n"], adapt["db"], adapt["project"], adapt["plan"]
    plan.write_text(json.dumps({"editions": editions, "tasks": [{"id": "t", "edition": "kids", "blocks": ["b1"]},
                                                                {"id": "t", "edition": "lite", "blocks": ["b2"]}]}))
    assert "任务 id 重复" in project("adapt", "init", "demo", "--plan", plan)[2]  # one harness must tell tasks apart
    for task in ("lite.b2", "kids.b1", "kids.b2", "lite.b1"):  # one normalize harness serves both editions
        rewrite(w, task, "稿")
        assert normalize(n, task, text_rows("文"))[0] == 0
    assert {t["id"]: t["state"] for t in run(n, "status")[1]["tasks"]} == {
        "kids.b1": "normalized", "kids.b2": "normalized", "lite.b1": "normalized", "lite.b2": "normalized"}
    assert block(db, "b2.kids")[0]["visible"] == ["b1.kids"] and block(db, "b2.lite")[0]["visible"] == ["b1.lite"]


def test_edition_inherits_confirmed_independent_entries(adapt):
    w, n, db, project = adapt["w"], adapt["n"], adapt["db"], adapt["project"]
    originals = [block(db, bid)[0] for bid in ("b1", "b2")]
    edit_source(db, [{"kind": "block", "op": "replace", "id": b["id"], "data": {**b, "visible": [], "entry": True}}
                     for b in originals])
    for task in ("kids.b1", "kids.b2"):
        rewrite(w, task, "稿")
        assert normalize(n, task, text_rows("文"))[0] == 0
    assert block(db, "b2.kids")[0]["visible"] == []
    review_before_translation(project)
    code, result, _ = project("loop", "add-blocks", "demo", "--block", "b1.kids", "--block", "b2.kids")
    assert code == 0 and result["added"] == ["b1.kids", "b2.kids"]


def test_normalize_follows_the_current_draft_and_reports_problems(adapt):
    w, n, db = adapt["w"], adapt["n"], adapt["db"]
    rewrite(w, "kids.b1", "旧い稿")
    old = run(n, "packet", "kids.b1")[1]
    rewrite(w, "kids.b1", "新しい稿")
    assert run(w, "status")[1]["tasks"][0]["state"] == "draft"  # waiting for the normalizer, not "stale"
    (n / "e.json").write_text(json.dumps({"blocks": text_rows("旧")}, ensure_ascii=False), encoding="utf-8")
    code, reply = run(n, "submit", "kids.b1", "e.json", "--expected-inputs", old["input_signature"])
    assert code == 2 and "改写稿已更新" in reply
    code, reply = normalize(n, "kids.b1", [{"rows": [{"type": "text", "speaker_id": None, "text": "x", "derived_from": [{"a": 1}]},
                                                     {"type": ["text"], "speaker_id": None, "text": "y"},
                                                     {"type": "text", "speaker_id": None, "text": "z", "translatable": "no"}]}])
    assert code == 1 and len(reply["problems"]) == 3
    rows = [{"type": "mixed", "speaker_id": "001", "text": "ミナ：来た",
             "segments": [{"type": "dialogue", "start": 0, "end": 3}, {"type": "narration", "start": 3, "end": 5}]},
            {"type": "system", "speaker_id": None, "text": " ", "translatable": False}]
    code, reply = normalize(n, "kids.b1", [{"rows": rows}])
    assert code == 0, reply
    assert run(n, "status")[1]["tasks"][0]["state"] == "normalized"
    edit_row(db, "1:0", text="橋を渡った")
    assert run(w, "status")[1]["tasks"][0]["state"] == "stale"  # the original changed: rewrite again


def test_editions_in_other_stages(adapt, tmp_path):
    w, n, db, project = adapt["w"], adapt["n"], adapt["db"], adapt["project"]
    base = project.root / "harnesses" / "demo"
    rewrite(w, "kids.b1", "稿")
    normalize(n, "kids.b1", text_rows("一", "二"))
    # Reading coverage is the original work only.
    assert project("harness", "create", "demo", "reading", "--id", "r")[0] == 0
    assert launch(base / "stage-2-reading" / "harness-r", "status")[1].splitlines()[0] == "梗概 0/2，未提交 b1 b2"
    # A guide revealed at an original block reaches the edition block adapted from it.
    body = tmp_path / "late.md"
    body.write_text("后来的指导", encoding="utf-8")
    assert project("guide", "set", "demo", "late", "--stage", "translate", "--reveal-after", "b1", "--body", body)[0] == 0
    assert [i["guide"] for i in project("guide", "preview", "demo", "translate", "b1.kids")[1]["briefing"]] == ["late"]
    # The edition is its own story line: its task opens without waiting for the original's.
    plan = tmp_path / "loop.json"
    plan.write_text(json.dumps({"tasks": [{"id": "a", "block": "b1"}, {"id": "b", "block": "b2"}, {"id": "c", "block": "b1.kids"}]}))
    review_before_translation(project)
    assert project("loop", "init", "demo", "--plan", plan)[0] == 0
    assert project("harness", "create", "demo", "translate", "--id", "p1")[0] == 0
    assert project("loop", "channel", "demo", "p1")[0] == 0
    p1 = base / "stage-5-translate" / "harness-p1"
    progress = work(p1, "status")[1]
    assert progress["current"] == "b1" and work(p1, "packet", "b1.kids")[0] == 0
    # The review plan drops edition blocks that a later normalize removed.
    rewrite(w, "kids.b2", "稿")
    normalize(n, "kids.b2", text_rows("三") + text_rows("四"))
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"blocks": ["b2.kids", "b2.kids.2"], "core": "channel:p1", "alternatives": ["channel:p2"]}))
    assert project("review", "init", "demo", "--plan", review)[0] == 0
    normalize(n, "kids.b2", text_rows("三"))
    assert [b["block"] for b in project("review", "status", "demo")[1]["blocks"]] == ["b2.kids"]


def test_end_check_and_editions_on_the_command_line(adapt, tmp_path):
    w, n, project = adapt["w"], adapt["n"], adapt["project"]
    rewrite(w, "kids.b1", "稿")
    normalize(n, "kids.b1", text_rows("一"))
    assert project("end", "check", "demo")[0] == 1  # no final texts yet
    assert project("end", "show", "demo", "--edition", "kids")[1]["total"] == 1
    assert "没有改写版本 nope" in project("end", "export", "demo", "--edition", "nope", "--out", tmp_path / "x.json")[2]


def test_tags_keep_rows_and_note_and_codex_writes_data_only(project, tmp_path):
    spec = tmp_path / "verse.json"
    spec.write_text(json.dumps({"kind": "register"}), encoding="utf-8")
    assert project("tags", "define", "demo", "verse", "--input", spec)[0] == 0
    assert project("tags", "define", "demo", "mina", "--input", spec)[0] == 0
    with Store(project.db()) as s:
        s.put_knowledge("blocktags:b1", None, {"tags": ["verse"], "rows": {"verse": ["1:1"]}, "by": "agent", "note": "诗行"})
    assert project("tags", "set", "demo", "b1", "--tag", "verse", "--tag", "mina")[0] == 0
    entry = project("tags", "list", "demo")[1]["blocks"]["b1"]
    assert entry["rows"] == {"verse": ["1:1"]} and entry["note"] == "诗行"
    for stage, writable in (("translate", "data"), ("unification", "demo")):
        assert project("harness", "create", "demo", stage, "--id", stage[:3])[0] == 0
    import tomllib
    def roots(folder, hid):
        path = project.root / "harnesses" / "demo" / folder / f"harness-{hid}" / ".codex" / "config.toml"
        return [Path(r) for r in tomllib.loads(path.read_text(encoding="utf-8"))["sandbox_workspace_write"]["writable_roots"]]
    demo = project.layout.project("demo")
    assert roots("stage-5-translate", "tra") == [demo / "data"]
    assert roots("stage-4-unification", "uni") == [demo]          # stage 4 also writes guides


def chapter_starts_at_b2(db):
    with Store(db) as s:
        return {"kind": "chapter", "op": "replace", "id": "c1",
                "data": {**json.loads(s.conn.execute("SELECT data FROM chapter WHERE id='c1'").fetchone()[0]), "first_block": "b2"}}


def two_edition_blocks(adapt):
    for task in ("kids.b1", "kids.b2"):
        rewrite(adapt["w"], task, "稿")
        assert normalize(adapt["n"], task, text_rows("一"))[0] == 0
    assert block(adapt["db"], "b2.kids")[0]["visible"] == ["b1.kids"]


def test_excluded_original_is_pruned_and_later_tasks_still_add(adapt):
    db, project = adapt["db"], adapt["project"]
    two_edition_blocks(adapt)
    b2 = block(db, "b2")[0]
    edit_source(db, [chapter_starts_at_b2(db), {"kind": "block", "op": "replace", "id": "b2", "data": {**b2, "visible": []}},
                     {"id": "1:0", "op": "exclude"}, {"id": "1:1", "op": "exclude"}, {"kind": "block", "op": "exclude", "id": "b1"}])
    assert [b["id"] for b in project("adapt", "status", "demo")[1]["orphans"]] == ["b1.kids"]
    code, reply, err = project("adapt", "prune", "demo")
    assert code == 0 and reply["excluded"] == ["b1.kids"], err
    assert block(db, "b1.kids")[0] is None and block(db, "b2.kids")[0]["visible"] == []
    assert project("adapt", "check", "demo")[1]["pending"] == ["kids.b2: stale"]  # b2 itself changed; nothing orphaned
    # The stored task on the excluded b1 no longer blocks adding tasks.
    edit_source(db, [{"kind": "block", "op": "add", "id": "b3", "data": {"id": "b3", "order": 3, "chapter": "c1", "title": None, "visible": ["b2"]}},
                     {"op": "add", "id": "3:0", "block": "b3", "data": {"id": "3:0", "type": "text", "speaker_id": None, "text": "終"}}])
    code, reply, err = project("adapt", "add-blocks", "demo", "--block", "b3")
    assert code == 0 and reply["added"] == 1, err


def test_reimport_without_an_original_keeps_the_rest_of_the_edition(adapt, source_dir):
    db, project = adapt["db"], adapt["project"]
    two_edition_blocks(adapt)
    lines = lambda name: [json.loads(line) for line in (source_dir / name).read_text(encoding="utf-8").splitlines() if line.strip()]
    blocks = [{**b, "visible": []} for b in lines("blocks.jsonl") if b["id"] != "b1"]
    (source_dir / "blocks.jsonl").write_text("".join(json.dumps(b) + "\n" for b in blocks), encoding="utf-8")
    (source_dir / "chapters.jsonl").write_text(json.dumps({**lines("chapters.jsonl")[0], "first_block": "b2"}) + "\n", encoding="utf-8")
    (source_dir / "rows" / "b1.jsonl").unlink()
    code, _, err = project("source", "import", "demo", source_dir)
    assert code == 0, err
    assert block(db, "b1.kids")[0] is None and block(db, "b2.kids")[0]["visible"] == []
    assert project("adapt", "prune", "demo")[1]["excluded"] == []
    assert project("adapt", "check", "demo")[1]["pending"] == ["kids.b2: stale"]


def test_a_draft_counts_only_for_the_blocks_it_was_written_from(adapt):
    w, n, db, project = adapt["w"], adapt["n"], adapt["db"], adapt["project"]
    rewrite(w, "kids.b1", "稿")
    assert normalize(n, "kids.b1", text_rows("一"))[0] == 0
    adapt["plan"].write_text(json.dumps({"editions": [{"id": "kids", "rewrite": "w", "normalize": "n"}],
                                         "tasks": [{"id": "kids.all", "edition": "kids", "blocks": ["b1", "b2"]}]}), encoding="utf-8")
    assert project("adapt", "init", "demo", "--plan", adapt["plan"])[0] == 0
    assert run(n, "status")[1]["tasks"][0]["state"] == "pending"  # the b1-only draft is not this task's
    assert run(w, "packet", "kids.all")[1]["current_draft"] is None and run(n, "packet", "kids.all")[0] == 2
    rewrite(w, "kids.all", "稿")  # the same text, now written from both blocks
    assert run(n, "status")[1]["tasks"][0]["state"] == "draft"
    assert normalize(n, "kids.all", text_rows("合"))[0] == 0
    assert run(n, "status")[1]["tasks"][0]["state"] == "normalized" and project("adapt", "prune", "demo")[0] == 0
    assert project("adapt", "check", "demo")[0] == 0
    edit_row(db, "2:0", text="八つの橋")
    assert run(n, "status")[1]["tasks"][0]["state"] == "stale"  # the second block counts too


def test_plan_block_lists_are_type_checked(make_adapt):
    adapt = make_adapt(knowledge=False)
    project, plan = adapt["project"], adapt["plan"]
    editions = [{"id": "kids", "rewrite": "w", "normalize": "n"}]
    for bad, message in (({"editions": editions, "tasks": [{"id": "x", "edition": "kids", "blocks": [["b1"]]}]}, "原作块 id 数组"),
                         ({"editions": editions, "tasks": "auto", "blocks": "b1"}, "blocks 必须是原作剧情块 id 数组"),
                         ({"editions": [{"id": "kids", "rewrite": ["w"], "normalize": "n"}], "tasks": "auto", "blocks": ["b1"]}, "harness"),
                         ({"editions": editions, "tasks": [{"id": "x", "edition": ["kids"], "blocks": ["b1"]}]}, "已登记的 edition"),
                         ([], "JSON 对象")):
        plan.write_text(json.dumps(bad), encoding="utf-8")
        code, _, err = project("adapt", "init", "demo", "--plan", plan)
        assert code == 2 and message in err, (bad, err)
