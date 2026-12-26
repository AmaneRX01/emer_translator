"""Measure consistency costs on a generated project in a temporary directory.

Builds a source of ``--blocks`` x ``--rows`` lines with a few terms and scoped rules, gives every
line an initial translation, then times listing every sentence with no verdicts (the status index
removed), with verdicts read back from disk, warm, one sentence, a source edit and its revert, an
unrelated knowledge addition, and a work-wide fact that every sentence must be rechecked against.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cli"))
from emt.database import Store, translations, source_delta
from emt.paths import Layout
from emt.validation.source import Source


def write_jsonl(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")


def generate(folder, db, blocks, rows):
    source = folder / "input"
    ids = [f"b{n:04d}" for n in range(blocks)]
    write_jsonl(source / "blocks.jsonl", [{"id": b, "order": n, "chapter": "c1", "title": b, "visible": ids[:n]}
                                          for n, b in enumerate(ids)])
    write_jsonl(source / "chapters.jsonl", [{"id": "c1", "title": "一", "first_block": ids[0]}])
    write_jsonl(source / "speakers.jsonl", [{"id": f"{n:03d}", "name": f"人物{n}", "blank": False} for n in range(8)])
    for n, b in enumerate(ids):
        write_jsonl(source / "rows" / f"{b}.jsonl", [
            {"id": f"{n}:{i}", "type": "text", "speaker_id": f"{i % 8:03d}", "text": f"橋を渡る{n}の{i}行目", "translatable": True}
            for i in range(rows)])
    store = Store(db, create=True)
    store.init_meta({"name": "benchmark", "source_language": "ja", "target_language": "zh-Hans"})
    store.replace_source(Source(source))
    store.put_knowledge("term:橋", None, {"source": "橋", "target": "桥"})
    for n in range(0, blocks, 10):
        store.put_knowledge(f"rule:r{n}", None, {"note": f"规则{n}", "status": "adopted", "visibility": {"spoiler_free": True}, "applies_to": {"blocks": [ids[n]]}})
    for n in range(blocks):
        for i in range(rows):
            row = f"{n}:{i}"
            state = translations.get(store, row)
            translations.submit(store, row, "initial", state["token"], expected_inputs=state["inputs"]["initial"],
                                body=f"过桥{n}的第{i}行")
    store.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--blocks", type=int, default=20)
    parser.add_argument("--rows", type=int, default=50)
    parser.add_argument("--copy", type=Path, help="reuse or create the project in this directory")
    parser.add_argument("--profile", action="store_true", help="profile the cold listing")
    args = parser.parse_args()
    folder = args.copy or Path(tempfile.mkdtemp(prefix="emt-hash-benchmark-"))
    folder.mkdir(parents=True, exist_ok=True)
    results = {"copy": str(folder)}

    def timed(name, action):
        start = perf_counter()
        value = action()
        results[name] = round((perf_counter() - start) * 1000, 3)
        print(json.dumps({name: results[name]}, ensure_ascii=False), flush=True)
        return value

    db = Layout(folder).db("benchmark")  # the installation layout: projects/<name>/data/project.db
    if not db.exists():
        timed("generate_ms", lambda: generate(folder, db, args.blocks, args.rows))
    for path in db.parent.glob(f"{db.stem}.status.db*"):
        path.unlink()
    s = timed("open_ms", lambda: Store(db))
    try:
        if args.profile:
            import cProfile, pstats
            profiler = cProfile.Profile()
            profiler.enable()
        rows = timed("cold_all_ms", lambda: translations.list_rows(s))
        results["rows"] = len(rows)
        if args.profile:
            profiler.disable()
            pstats.Stats(profiler).sort_stats("cumtime").print_stats(25)
        s.close()
        s = Store(db)
        timed("indexed_all_ms", lambda: translations.list_rows(s))
        with Store(db, read_snapshot=True) as snap:
            snap_rows = timed("snapshot_all_ms", lambda: translations.list_rows(snap))
            assert len(snap_rows) == len(rows) and all(r["consistent"] for r in snap_rows)
        timed("warm_all_ms", lambda: translations.list_rows(s))
        row = rows[len(rows) // 2]["row"]
        timed("warm_sentence_ms", lambda: translations.get(s, row))
        before = json.loads(s.conn.execute("SELECT data FROM row WHERE id=?", (row,)).fetchone()[0])
        patch = timed("edit_ms", lambda: source_delta.apply(
            s, [{"op": "replace", "id": row, "data": {**before, "text": before["text"] + "。"}}], source_delta.version(s)))
        results["edited_consistent"] = timed("edited_sentence_ms", lambda: translations.get(s, row))["consistent"]
        assert results["edited_consistent"] is False
        timed("restore_ms", lambda: source_delta.revert(s, patch["patches"][0], source_delta.version(s)))
        results["restored_consistent"] = timed("restored_sentence_ms", lambda: translations.get(s, row))["consistent"]
        assert results["restored_consistent"] is True
        key = f"world:unrelated-{s.latest_seq()}"
        timed("unrelated_add_ms", lambda: s.put_knowledge(key, None, {"title": "参考", "body": "x"}))
        timed("after_unrelated_sentence_ms", lambda: translations.get(s, row))
        rule = {"note": "x", "status": "adopted", "applies_to": {"global": True}, "visibility": {"spoiler_free": True}}
        s.put_knowledge("rule:everywhere", None, rule)
        results["after_global_consistent"] = sum(r["consistent"] for r in timed("after_global_all_ms", lambda: translations.list_rows(s)))
        assert results["after_global_consistent"] == 0
        s.put_knowledge("rule:everywhere", None, rule, deleted=True)
        results["global_removed_consistent"] = sum(r["consistent"] for r in timed("global_removed_all_ms", lambda: translations.list_rows(s)))
        assert results["global_removed_consistent"] == len(rows)
    finally:
        s.close()
    results["status_db_bytes"] = db.with_suffix(".status.db").stat().st_size
    print(json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
