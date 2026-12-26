import json
import shutil
import subprocess
import sys
from threading import Thread
from http.server import ThreadingHTTPServer
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(INSTALL / "cli"), str(INSTALL), str(INSTALL / "ui" / "server")]


def write_jsonl(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")


def write_source(root):
    """The two-block sample every project fixture imports."""
    write_jsonl(root / "blocks.jsonl", [
        {"id": "b1", "order": 1, "chapter": "c1", "title": None, "visible": []},
        {"id": "b2", "order": 2, "chapter": "c1", "title": "二", "visible": ["b1"]},
    ])
    write_jsonl(root / "chapters.jsonl", [{"id": "c1", "title": "第一章", "first_block": "b1"}])
    write_jsonl(root / "speakers.jsonl", [{"id": "001", "name": "ミナ", "blank": False},
                                          {"id": "003", "name": None, "blank": True}])
    write_jsonl(root / "rows" / "b1.jsonl", [
        {"id": "1:0", "type": "text", "speaker_id": "001", "text": "橋を渡る", "translatable": True},
        {"id": "1:1", "type": "text", "speaker_id": "003", "text": "黒い列車\n二行目", "translatable": True},
    ])
    write_jsonl(root / "rows" / "b2.jsonl", [
        {"id": "2:0", "type": "text", "speaker_id": None, "text": "三つの橋", "translatable": True},
    ])
    return root


@pytest.fixture
def source_dir(tmp_path):
    return write_source(tmp_path / "source")


@pytest.fixture
def emt(tmp_path, monkeypatch):
    """Run the admin CLI against an isolated root; returns (code, parsed JSON or text)."""
    root = tmp_path / "root"
    monkeypatch.setenv("EMT_ROOT", str(root))

    def run(*args, cwd=None):
        from emt.main import main
        code, stdout, stderr = invoke(main, list(map(str, args)), cwd=cwd or tmp_path)
        try:
            out = json.loads(stdout)
        except ValueError:
            out = stdout
        return code, out, stderr
    run.root = root
    from emt.paths import Layout
    run.layout = Layout(root)
    run.db = lambda name="demo": run.layout.db(name)
    return run


@pytest.fixture(scope="session")
def project_template(tmp_path_factory):
    """projects/demo after `project init` + `source import`, built once: neither stores absolute paths."""
    from emt.main import main
    base = tmp_path_factory.mktemp("template")
    source = write_source(base / "source")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("EMT_ROOT", str(base / "root"))
        for args in (["project", "init", "demo"], ["source", "import", "demo", str(source)]):
            code, _, err = invoke(main, args, cwd=base)
            assert code == 0, err
    return base / "root" / "projects" / "demo"


@pytest.fixture
def project(emt, source_dir, project_template):
    """An imported project `demo`; `source_dir` holds the same files it was imported from."""
    shutil.copytree(project_template, emt.layout.project("demo"))
    return emt


@pytest.fixture(scope="session")
def store_template(tmp_path_factory):
    """A project folder whose closed database holds the sample source, built once: its `data` and `config`."""
    from emt.database import Store
    from emt.validation.source import Source
    base = tmp_path_factory.mktemp("store")
    project = base / "project"
    with Store(project / "data" / "project.db", create=True) as s:
        s.init_meta({"name": "test", "target_language": "zh-Hans", "source_language": "ja"})
        s.replace_source(Source(write_source(base / "source")))
    return project


@pytest.fixture
def store(tmp_path, source_dir, store_template):
    """An open project database with the sample source, outside any installation."""
    from emt.database import Store
    shutil.copytree(store_template, tmp_path, dirs_exist_ok=True)
    with Store(tmp_path / "data" / "project.db") as s:
        yield s


def source_row(s, rid="1:0"):
    """The stored data of one source row in the open store `s`."""
    return json.loads(s.conn.execute("SELECT data FROM row WHERE id=?", (rid,)).fetchone()[0])


def edit_source(db, operations):
    """Apply source-delta operations to the database at `db` at its current version."""
    from emt.database import Store, source_delta as sd
    with Store(db) as s:
        return sd.apply(s, operations, sd.version(s))


def edit_row(db, rid, **changes):
    """Replace one source row with its stored data updated by `changes`."""
    from emt.database import Store
    with Store(db) as s:
        data = source_row(s, rid)
    return edit_source(db, [{"id": rid, "op": "replace", "data": {**data, **changes}}])


KIDS = ({"id": "kids", "rewrite": "w", "normalize": "n"},)


@pytest.fixture
def make_adapt(project, tmp_path):
    """Stage-8 harnesses w (rewrite) and n (normalize) and an "auto" plan over b1 and b2 for `editions`.
    With `knowledge`, a stage-4 harness u first records both synopses and the world entry `bridge` (b1)."""
    from test_translate import put

    def make(editions=KIDS, knowledge=True):
        base = project.root / "harnesses" / "demo"
        if knowledge:
            assert project("harness", "create", "demo", "unification", "--id", "u")[0] == 0
            u = base / "stage-4-unification" / "harness-u"
            for b, r in (("b1", "1:0"), ("b2", "2:0")):
                put(u, f"synopsis:{b}", {"summary": f"{b} 梗概", "refs": [r], "sources": []})
            put(u, "world:bridge", {"title": "桥", "body": "三座桥",
                                    "visibility": {"spoiler_free": True}})
        for role, hid in (("rewrite", "w"), ("normalize", "n")):
            code, _, err = project("harness", "create", "demo", "adapt", "--role", role, "--id", hid)
            assert code == 0, err
        plan = tmp_path / "adapt.json"
        plan.write_text(json.dumps({"editions": list(editions), "tasks": "auto", "blocks": ["b1", "b2"]}), encoding="utf-8")
        code, _, err = project("adapt", "init", "demo", "--plan", plan)
        assert code == 0, err
        return {"project": project, "w": base / "stage-8-adapt" / "harness-w", "n": base / "stage-8-adapt" / "harness-n",
                "db": project.db(), "plan": plan}
    return make


@pytest.fixture
def adapt(make_adapt):
    return make_adapt()


@pytest.fixture
def api_url(project, tmp_path):
    from api import Api
    from serve import make_handler
    from emt.paths import Layout

    api = Api(Layout(project.root))
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api, tmp_path / "nodist")) as httpd:
        httpd.daemon_threads = False
        thread = Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}/api/"
        finally:
            httpd.shutdown()
            thread.join()
    for pool in api.pools.values():
        while not pool.idle.empty():
            pool.idle.get_nowait().close()


def invoke(entry, *args, cwd):
    """Run the real parser, dispatcher and store in the test's temporary workspace."""
    out, err = StringIO(), StringIO()
    with chdir(cwd), redirect_stdout(out), redirect_stderr(err):
        try:
            code = entry(*args)
        except SystemExit as exc:  # argparse --help
            code = exc.code
    return code, out.getvalue(), err.getvalue()


def launch(directory, *args):
    from emt.main import run_stage
    entry = next(directory.glob("*.py"))
    return invoke(run_stage, directory, entry.stem, list(map(str, args)), cwd=directory)


def call(directory, *args):
    """(exit code, payload or error) of a launcher command, for stages whose output is text only."""
    from emt.errors import ToolError
    from emt.main import execute_stage
    entry = next(directory.glob("*.py"))
    with chdir(directory):
        try:
            result = execute_stage(directory, entry.stem, list(map(str, args)))[0]
        except ToolError as exc:
            return 2, str(exc)
    payload, code = result if isinstance(result, tuple) else (result, 0)
    return code, payload


def launch_process(directory, *args, script=None):
    """Exercise the installed script's bootstrap, interpreter and import path."""
    script = script or next(Path(directory).glob("*.py"))
    proc = subprocess.run([sys.executable, str(script), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", cwd=directory, timeout=15)
    return proc.returncode, proc.stdout, proc.stderr


def confirm_bindings(u):
    code, result = call(u, "binding-plan")
    assert code == 0, result
    plan = result["template"]
    for item in plan.values():
        if item["decision"] == "pending":
            item["decision"] = "keep"
    (u / "review.json").write_text(json.dumps(plan), encoding="utf8")
    code, preview = call(u, "binding-plan", "review.json")
    assert code == 0, preview
    code, result = call(u, "binding-apply", "review.json", "--confirmed", preview["token"])
    assert code == 0, result


def review_before_translation(project):
    u = project.root / "harnesses/demo/stage-4-unification/harness-u"
    if not u.exists():
        assert project("harness", "create", "demo", "unification", "--id", "u")[0] == 0
    confirm_bindings(u)
