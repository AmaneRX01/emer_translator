import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import launch


@pytest.fixture
def server(project, api_url):
    code, _, err = project("harness", "create", "demo", "reading", "--id", "a")
    assert code == 0, err
    d = project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-a"
    (d / "r.json").write_text(json.dumps({"block": "b1", "summary": "过桥", "refs": ["1:0"], "findings": []}), encoding="utf-8")
    assert launch(d, "submit", "reading", "r.json")[0] == 0
    return api_url


def call(url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={**({"Content-Type": "application/json"} if data else {}),
                                                          **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null"), r.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else None, e.headers


def test_reads(server):
    assert call(server + "projects")[1] == {"projects": ["demo"]}
    status, blocks, headers = call(server + "p/demo/blocks")
    assert status == 200 and blocks["blocks"][0]["artifacts"] == ["a/reading"]
    assert blocks["chapters"][0]["first_block"] == blocks["blocks"][0]["id"]
    assert call(server + "p/demo/blocks", headers={"If-None-Match": headers["ETag"]})[0] == 304
    _, block, _ = call(server + "p/demo/block/b1?limit=1")
    assert len(block["rows"]) == 1 and block["artifacts"][0]["content"]["summary"] == "过桥"
    assert call(server + "p/demo/block/nope")[0] == 404
    assert call(server + "p/missing/blocks")[0] == 404


def test_source_page_skips_translation_work(server, monkeypatch):
    from emt.database import translations
    from emt.documents import catalog

    url = server + "p/demo/block/b1?limit=1&offset=1"
    status, full, _ = call(url)
    assert status == 200 and full["rows"][0].pop("translation") is not None

    def unexpected_lookup(*args):
        raise AssertionError("Reading source must not scan project documents or compute translation state")

    monkeypatch.setattr(translations, "get", unexpected_lookup)
    monkeypatch.setattr(catalog, "stamp", unexpected_lookup)
    assert call(server + "p/demo/blocks")[0] == 200
    status, source, _ = call(url + "&translations=0")
    assert status == 200 and source == full


def test_overlapping_overviews_leave_source_readers_available(server, monkeypatch):
    import api
    import workflow

    release = threading.Event()
    # All but the worker computing the overview must join the pending result.
    waiting = threading.Barrier(api.POOL_SIZE)
    calls = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            waiting.wait(timeout=5)
            return super().result(timeout)

    def slow_overview(store):
        calls.append(store)
        assert release.wait(timeout=10)
        return {"done": True}

    monkeypatch.setattr(api, "Future", ObservedFuture)
    monkeypatch.setattr(workflow, "overview", slow_overview)
    with ThreadPoolExecutor(api.POOL_SIZE) as clients:
        requests = [clients.submit(call, server + "p/demo/w/overview") for _ in range(api.POOL_SIZE)]
        try:
            waiting.wait(timeout=5)
            assert call(server + "p/demo/block/b1?translations=0")[0] == 200
        finally:
            release.set()
        assert all(request.result()[1] == {"done": True} for request in requests)
    assert len(calls) == 1


def test_reading_summary_is_read_only(server):
    seq = call(server + "p/demo/changes?wait=0")[1]["seq"]
    body = {"harness": "a", "kind": "reading", "key": "b1", "status": "reviewed", "note": "好", "rev": 0}
    status, error, _ = call(server + "p/demo/review", body)
    assert status == 400 and "梗概" in error["error"]
    assert call(server + f"p/demo/changes?since={seq}&wait=0")[1]["seq"] == seq
    summary = call(server + "p/demo/block/b1?translations=0")[1]["artifacts"][0]
    assert summary["content"]["refs"] == ["1:0"] and summary["review"] is None


def test_review_write_and_conflict(server, project):
    reader = project.root / "harnesses" / "demo" / "stage-2-reading" / "harness-a"
    (reader / "world.json").write_text(json.dumps({"topic": "b2", "title": "桥",
        "entries": [{"status": "observed", "note": "三座桥", "refs": ["2:0"]}]}), encoding="utf-8")
    assert launch(reader, "submit", "world", "world.json")[0] == 0
    seq = call(server + "p/demo/changes?wait=0")[1]["seq"]
    body = {"harness": "a", "kind": "world", "key": "b2", "status": "reviewed", "note": "好", "rev": 0}
    status, review, _ = call(server + "p/demo/review", body)
    assert status == 200 and review["rev"] == 1
    assert call(server + "p/demo/review", body)[0] == 409
    changes = call(server + f"p/demo/changes?since={seq}&wait=0")[1]
    assert changes["seq"] == seq + 1
    block = call(server + "p/demo/block/b2")[1]
    assert block["artifacts"][0]["review"]["note"] == "好" and not block["artifacts"][0]["review"]["stale"]


def test_foreign_host_and_origin_refused(server):
    assert call(server + "projects", headers={"Host": "evil.example"})[0] == 403
    body = {"harness": "a", "kind": "reading", "key": "b1", "status": "reviewed", "note": "", "rev": 0}
    assert call(server + "p/demo/review", body, headers={"Origin": "http://evil.example"})[0] == 403


def test_a_restarted_server_does_not_confirm_earlier_responses(api_url, monkeypatch):
    import serve
    headers = call(api_url + "p/demo/blocks")[2]
    assert call(api_url + "p/demo/blocks", headers={"If-None-Match": headers["ETag"]})[0] == 304
    monkeypatch.setattr(serve, "BOOT", "restarted")
    assert call(api_url + "p/demo/blocks", headers={"If-None-Match": headers["ETag"]})[0] == 200


def test_shutdown_needs_the_running_servers_token(api_url):
    assert call(api_url + "server/shutdown", {})[0] == 404
    assert call(api_url + "server/shutdown", {}, headers={"X-EMT-Shutdown": "guess"})[0] == 404
    assert call(api_url + "projects")[0] == 200


def test_restart_replaces_the_previous_server_process(project, tmp_path):
    import os
    import socket
    import subprocess
    import sys
    from serve import HERE

    def free_port():
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    port, state = free_port(), tmp_path / "run"
    record = state / f"serve-{port}.json"
    env = {**os.environ, "EMT_ROOT": str(project.root)}
    command = [sys.executable, str(HERE / "serve.py"), "--port", str(port), "--state-dir", str(state),
               "--dist", str(tmp_path / "nodist")]

    def start():
        return subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

    def serving(proc):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                if json.loads(record.read_text(encoding="utf-8"))["pid"] == proc.pid:
                    return call(f"http://127.0.0.1:{port}/api/projects")[0] == 200
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        return False

    first = start()
    second = None
    try:
        assert serving(first)
        second = start()
        assert serving(second)
        assert first.wait(timeout=15) == 0
        second.terminate()
        out = second.communicate(timeout=15)[0]
        assert f"已关闭此前在端口 {port} 上运行的审阅服务（PID {first.pid}）" in out
    finally:
        for proc in (first, second):
            if proc and proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=15)

    # A server from before this mechanism (address reuse on, no shutdown API) is refused, not joined; the
    # record the terminated server left behind is dropped as stale.
    with ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler) as legacy:
        thread = threading.Thread(target=legacy.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            result = subprocess.run(command, env=env, capture_output=True, text=True, encoding="utf-8", timeout=15)
        finally:
            legacy.shutdown()
            thread.join()
    assert result.returncode == 1 and "已被占用" in result.stderr and not record.exists()


def test_static_files_revalidate_and_reuse_compression(api_url, tmp_path):
    import gzip
    dist = tmp_path / "nodist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("x" * 10000, encoding="utf-8")
    root = api_url[:-len("api/")]
    def get(path, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(root + path, headers=headers or {}), timeout=10) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers
    status, body, headers = get("")
    assert status == 200 and body == b"<!doctype html>" and headers["Cache-Control"] == "no-cache"
    assert get("", {"If-None-Match": headers["ETag"]})[0] == 304
    for _ in range(2):
        status, body, headers = get("assets/app.js", {"Accept-Encoding": "gzip"})
        assert headers["Content-Encoding"] == "gzip" and gzip.decompress(body) == b"x" * 10000
        assert "immutable" in headers["Cache-Control"]


def raw(port, data):
    import socket
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(data)
        out = b""
        try:
            while chunk := s.recv(65536):
                out += chunk
        except socket.timeout:
            out += b"<timeout>"
    return out


def test_rejected_requests_close_the_connection_and_bad_input_is_400(project, api_url):
    port = int(api_url.split(":")[2].split("/")[0])
    host = f"Host: 127.0.0.1:{port}\r\n".encode()
    payload = json.dumps({"file": "pwned", "stage": ["translate"], "text": "injected"}).encode()
    inner = (b"POST /api/p/demo/w/guide/set HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\n"
             b"Content-Length: " + str(len(payload)).encode() + b"\r\nConnection: close\r\n\r\n" + payload)
    outer = (b"POST /api/p/demo/w/guide/set HTTP/1.1\r\n" + host + b"Origin: http://evil.example\r\n"
             b"Content-Type: text/plain;charset=UTF-8\r\nContent-Length: " + str(len(inner)).encode() + b"\r\n\r\n" + inner)
    reply = raw(port, outer)  # a smuggled request in the body of a refused one must not run
    assert reply.count(b"HTTP/1.1 ") == 1 and b"403" in reply
    assert call(api_url + "p/demo/w/guides")[1]["guides"] == []
    assert call(api_url + "p/demo/block/b1?limit=x")[0] == 400
    deep = b"[" * 5000 + b"]" * 5000
    reply = raw(port, b"POST /api/p/demo/review HTTP/1.1\r\n" + host + b"Content-Type: application/json\r\nContent-Length: "
                + str(len(deep)).encode() + b"\r\nConnection: close\r\n\r\n" + deep)
    assert b"HTTP/1.1 400" in reply


@contextmanager
def serving(root, tmp_path, **options):
    """A server of its own (its Api and handler options are the test's), shut down with its readers."""
    from api import Api
    from serve import make_handler
    from emt.paths import Layout

    api = Api(Layout(root))
    with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(api, tmp_path / "nodist", **options)) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield api, httpd.server_port
        finally:
            httpd.shutdown()
            thread.join(timeout=10)
            for pool in api.pools.values():
                while not pool.idle.empty():
                    pool.idle.get_nowait().close()


def test_a_project_held_by_a_writer_does_not_stall_other_projects(project, source_dir, tmp_path):
    from emt.database.project_lock import locked
    assert project("project", "init", "other")[0] == 0
    assert project("source", "import", "other", source_dir)[0] == 0
    with serving(project.root, tmp_path) as (api, port), ThreadPoolExecutor(1) as clients:
        url = f"http://127.0.0.1:{port}/api/p/"
        with locked(project.root / "projects" / "demo" / "data" / "project.db"):  # a CLI writer at work
            held = clients.submit(call, url + "demo/blocks")
            deadline = time.monotonic() + 5
            while "demo" not in api.opening and time.monotonic() < deadline:
                time.sleep(0.01)
            assert "demo" in api.opening and not held.done()
            started = time.monotonic()
            assert call(url + "other/blocks")[0] == 200
            assert time.monotonic() - started < 5
        assert held.result(timeout=10)[0] == 200


def test_a_failed_pool_open_is_reported_at_once(project, monkeypatch):
    import api
    from emt.errors import ToolError
    from emt.paths import Layout

    opened = []

    class Busy:
        def __init__(self, path):
            opened.append(path)
            raise ToolError("项目正在写入，请稍后重试")

    service = api.Api(Layout(project.root))
    monkeypatch.setattr(api, "Pool", Busy)
    for _ in range(2):  # the second request does not wait out another full lock timeout
        with pytest.raises(api.RequestError) as failure:
            service.pool("demo")
        assert failure.value.status == 503 and "稍后重试" in str(failure.value)
    assert len(opened) == 1
    monkeypatch.undo()
    monkeypatch.setattr(api, "RETRY_AFTER", 0)
    pool = service.pool("demo")
    try:
        assert service.pool("demo") is pool
    finally:
        while not pool.idle.empty():
            pool.idle.get_nowait().close()


def test_a_stalled_body_times_out_but_long_polls_do_not(project, tmp_path):
    with serving(project.root, tmp_path, timeout=0.1) as (_, port):
        url = f"http://127.0.0.1:{port}/api/p/demo/"
        seq = call(url + "changes?wait=0")[1]["seq"]
        started = time.monotonic()
        assert call(url + f"changes?since={seq + 1}&wait=0.3")[1]["seq"] == seq  # sleeps longer than the socket timeout
        assert time.monotonic() - started >= 0.3
        started = time.monotonic()
        reply = raw(port, f"POST /api/p/demo/w/tags/edit-block HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                          "Content-Type: application/json\r\nContent-Length: 100\r\n\r\n{\"block\":".encode())
        assert b"<timeout>" not in reply and time.monotonic() - started < 4  # the server closed the connection
