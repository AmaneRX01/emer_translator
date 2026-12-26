"""Local review server: python ui/server/serve.py [--host 0.0.0.0] [--port 8770].

Starting it again on a port where this checkout's server already runs shuts the old one down first, so the
browser never talks to a process still running code from before an update."""
from __future__ import annotations

import argparse
import errno
import gzip
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import error as url_error, request as url_request
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "cli"), str(HERE)]

from emt.consistency.inputs import operation  # noqa: E402
from emt.errors import ToolError  # noqa: E402
from emt.paths import Layout  # noqa: E402
from api import Api, RequestError  # noqa: E402
import finder  # noqa: E402
import workflow  # noqa: E402

DIST = HERE.parent / "web" / "dist"
MAX_BODY = 4 * 1024 * 1024  # whole word lists and guide bodies are saved in one request
# Each blocking socket read or write gives up after this long, so a client that announces more body than it
# sends (or goes silent mid-request) cannot pin a thread. /changes long-polls by sleeping on the server side,
# not by reading the socket, so its wait (up to 55 s) is unaffected; idle keep-alive connections close.
SOCKET_TIMEOUT = 30
# The running server of each port: {pid, host, port, token}. The token, readable only through this checkout's
# files, authorizes the shutdown request a newly started server sends to its predecessor.
STATE_DIR = HERE / ".run"
SHUTDOWN_HEADER = "X-EMT-Shutdown"
REPLACE_WAIT = 10  # seconds the old server gets to release the port before it is terminated
# Part of every ETag derived from data versions: a restarted server (possibly running updated code) never
# confirms a response the browser cached from an earlier process with a 304.
BOOT = secrets.token_hex(4)


class Server(ThreadingHTTPServer):
    """Refuses a port another process listens on. On Windows ``SO_REUSEADDR`` lets a second server bind a port
    already in use, leaving the old one to answer some requests, so there the socket is exclusive instead."""
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    shutdown_token = None

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def local_target(name):
    """Loopback / private IP literals or localhost; DNS names are refused (DNS rebinding)."""
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def host_allowed(value):
    host = value.strip()
    if host.startswith("["):
        return local_target(host[1:host.find("]")] if "]" in host else host[1:])
    return local_target(host.rsplit(":", 1)[0] if host.count(":") == 1 else host)


def origin_allowed(origin, host):
    if origin == f"http://{host}":
        return True
    if not origin.startswith("http://"):
        return False
    name, _, port = origin[len("http://"):].rpartition(":")
    return port == "5173" and host_allowed(name)  # Vite dev server proxying /api


_STATIC = {}  # path -> (etag, body, gzip body or None, content type); built files change only on rebuild


def static_file(path):
    stat = path.stat()
    etag = f'W/"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    cached = _STATIC.get(path)
    if cached is None or cached[0] != etag:
        raw = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        packed = gzip.compress(raw, 9) if len(raw) > 4096 and not content_type.startswith("image/") else None
        cached = _STATIC[path] = (etag, raw, packed, content_type)
    return cached


def number(q, key, default, kind=int):
    try:
        return kind(q.get(key, default))
    except ValueError:
        raise RequestError(f"{key} 必须是数字", 400) from None


def make_handler(api, dist, timeout=SOCKET_TIMEOUT):
    dist = Path(dist).resolve()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            if os.environ.get("EMT_ACCESS_LOG"):
                sys.stderr.write(f"{time.strftime('%H:%M:%S')} {fmt % args}\n")

        def send(self, status, body, content_type="application/json; charset=utf-8", etag=None, cache="no-cache",
                 packed=None):
            raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            accepts = "gzip" in self.headers.get("Accept-Encoding", "")
            gz = accepts and (packed is not None or len(raw) > 4096 and not content_type.startswith("image/"))
            if gz:
                raw = packed if packed is not None else gzip.compress(raw, 5)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            if gz:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            if etag:
                self.send_header("ETag", etag)
            self.end_headers()
            self.wfile.write(raw)

        def guard(self):
            host = self.headers.get("Host", "")
            if not host_allowed(host):
                raise RequestError("仅允许本机或局域网地址访问", 403)
            origin = self.headers.get("Origin")
            if origin and not origin_allowed(origin, host):
                raise RequestError("请求来源不匹配", 403)

        def route(self, post):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            parts = [unquote(p) for p in url.path.strip("/").split("/")]
            if parts[:2] == ["api", "projects"] and not post:
                return self.send(200, api.projects())
            if parts == ["api", "server", "shutdown"] and post:
                return self.shutdown_server()
            if parts[:2] != ["api", "p"] or len(parts) < 4:
                raise RequestError("接口不存在", 404)
            project, name = parts[2], "/".join(parts[3:])
            if post:
                if name != "review" and not name.startswith("w/"):
                    raise RequestError("接口不存在", 404)
                if not self.headers.get("Content-Type", "").startswith("application/json"):
                    raise RequestError("需要 JSON 请求", 415)
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY or "Transfer-Encoding" in self.headers:
                    raise RequestError("请求内容过大或为空", 413)
                raw = self.rfile.read(size)
                self.body_read = True
                body = json.loads(raw.decode("utf-8"))
                if name == "review":
                    return self.send(200, api.save_review(project, body))
                api.pool(project)  # 404 for an unknown project before any write
                with api.write_lock(project):
                    result = workflow.post(api.layout, project, name[2:], body)
                    if name in ("w/translation-terms", "w/translation-terms/location"):
                        api.invalidate_stamp()
                    elif (name.startswith("w/guide/") or name == "w/tags/edit-guides"
                            or name.endswith(("/add-blocks", "/remove-blocks"))):
                        api.invalidate_stamp(project)
                    return self.send(200, result)
            if name == "changes":
                return self.send(200, api.changes(project, number(q, "since", 0), number(q, "wait", 25, float), q.get("files")))
            if (name == "w/loop/translate" and q.get("progress") == "1"
                    and q.get("catalog") != "1" and q.get("verify") == "1"):
                from emt.consistency.status import handoff_token
                with api.read(project) as store:
                    version = handoff_token(store)
                etag = f'W/"{BOOT}-handoff-{version}"'
                if self.headers.get("If-None-Match") == etag:
                    return self.not_modified(etag)
                body = api.pool(project).read_view("handoff", version, workflow.loop_view, "translate", False, True, True,
                                                   version_of=handoff_token)
                return self.send(200, body, etag=etag)
            if name == "w/reader-reports":
                with api.read(project) as store:
                    body = workflow.reader_reports(api.layout, project, store)
                return self.send(200, body, cache="no-store")
            if name in ("w/translation-terms", "w/translation-terms/location"):
                from emt.consistency.inputs import value_signature
                with api.read(project) as store:
                    body = operation(store, workflow.get, store, name[2:], q)
                etag = f'W/"{value_signature(body)}"'
                if self.headers.get("If-None-Match") == etag:
                    return self.not_modified(etag)
                return self.send(200, body, etag=etag)
            # Directory, find index, and source-only block responses depend solely on database events.
            seq = api.seq(project)
            source_only = name in ("blocks", "w/find") or (name.startswith("block/") and q.get("translations") == "0")
            etag = f'W/"{BOOT}-{seq}"' if source_only else f'W/"{BOOT}-{seq}-{api.stamp(project)}"'
            if self.headers.get("If-None-Match") == etag:
                return self.not_modified(etag)
            if name == "w/overview":
                return self.send(200, api.pool(project).read_view(
                    "overview", etag, workflow.overview,
                    version_of=lambda store: f'W/"{BOOT}-{store.latest_seq()}-{api.stamp(project)}"'), etag=etag)
            if name == "w/find":
                # The index depends only on database events; queries filter it in memory.
                idx = api.pool(project).read_view("find", seq, finder.index, version_of=lambda store: store.latest_seq())
                return self.send(200, finder.find(idx, q), etag=etag)
            with api.read(project) as store:
                if name == "blocks":
                    body = api.blocks(store)
                elif name.startswith("block/"):
                    body = operation(store, api.block, store, name[len("block/"):], number(q, "offset", 0),
                                     number(q, "limit", 200), translation_mode=q.get("translations", "full"))
                elif name == "search":
                    body = api.search(store, q.get("q", ""), number(q, "limit", 100))
                elif name.startswith("w/"):
                    body = operation(store, workflow.get, store, name[2:], q)
                else:
                    raise RequestError("接口不存在", 404)
            self.send(200, body, etag=etag)

        def static(self):
            relative = unquote(urlparse(self.path).path).lstrip("/") or "index.html"
            path = (dist / relative).resolve()
            if not path.is_relative_to(dist):
                raise RequestError("路径超出允许的目录", 403)
            if not path.is_file():
                path = dist / "index.html"
            if not path.is_file():
                raise RequestError("前端尚未构建：在 ui/web 运行 npm install && npm run build", 404)
            etag, raw, packed, content_type = static_file(path)
            cache = "public, max-age=31536000, immutable" if path.parent.name == "assets" else "no-cache"
            if self.headers.get("If-None-Match") == etag:
                return self.not_modified(etag)
            self.send(200, raw, content_type, etag=etag, cache=cache, packed=packed)

        def shutdown_server(self):
            """A successor started from this checkout asks this server to stop; anyone else sees no such API."""
            token = getattr(self.server, "shutdown_token", None)
            if not (token and ipaddress.ip_address(self.client_address[0]).is_loopback
                    and hmac.compare_digest(self.headers.get(SHUTDOWN_HEADER, ""), token)):
                raise RequestError("接口不存在", 404)
            self.send(200, {"pid": os.getpid()})
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def not_modified(self, etag):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def handle_request(self, post=False):
            self.body_read = False
            try:
                self.guard()
                if urlparse(self.path).path.startswith("/api/"):
                    self.route(post)
                elif post:
                    raise RequestError("接口不存在", 404)
                else:
                    self.static()
            except RequestError as exc:
                self.send(exc.status, {"error": str(exc)})
            except (ToolError, ValueError) as exc:
                self.send(400, {"error": str(exc)})
            except RecursionError:
                self.send(400, {"error": "请求内容嵌套过深"})
            except (ConnectionError, TimeoutError):  # client went away or stalled (Windows raises ConnectionAbortedError too)
                self.close_connection = True
            except Exception:
                import traceback
                traceback.print_exc()
                self.send(500, {"error": "服务内部错误，请查看服务日志"})
            finally:
                # A body left unread would be parsed as the next request on this connection, past the guard.
                if not self.body_read and (self.headers.get("Content-Length", "0") not in ("", "0")
                                           or "Transfer-Encoding" in self.headers):
                    self.close_connection = True

        def do_GET(self):
            self.handle_request()

        def do_POST(self):
            self.handle_request(post=True)

    Handler.timeout = timeout
    return Handler


def stop_previous(path):
    """Ask the server recorded for this port to shut down. Returns its pid once it has agreed, else None (no
    record, or nothing that knows the token answers: the record is stale)."""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        target = "127.0.0.1" if old["host"] in ("", "0.0.0.0", "::") else old["host"]
        request = url_request.Request(f"http://{target}:{old['port']}/api/server/shutdown", data=b"", method="POST",
                                      headers={SHUTDOWN_HEADER: old["token"]})
    except (OSError, ValueError, KeyError, TypeError):
        return None
    try:
        with url_request.urlopen(request, timeout=5) as reply:
            return json.loads(reply.read())["pid"]
    except (url_error.URLError, OSError, ValueError, KeyError):  # HTTPError is a URLError
        path.unlink(missing_ok=True)
        return None


def bind(host, port, handler, wait=0.0):
    """The server listening on (host, port), retrying for ``wait`` seconds while the port is in use; None if it
    stays in use."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return Server((host, port), handler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", None)):
                raise
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.1)


def write_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def clear_state(path):
    """Remove the record if it is still this process's (a successor may already have written its own)."""
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("pid") == os.getpid():
            path.unlink()
    except (OSError, ValueError):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="emer_translator 审阅界面")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 允许局域网访问")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--dist", default=str(DIST))
    ap.add_argument("--state-dir", default=str(STATE_DIR), help="记录各端口上运行中的服务，启动时据此关闭旧进程")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    layout = Layout()
    handler = make_handler(Api(layout), args.dist)
    state = Path(args.state_dir) / f"serve-{args.port}.json"
    old = stop_previous(state) if args.port else None
    server = bind(args.host, args.port, handler, REPLACE_WAIT if old else 0)
    if server is None and old:
        # It agreed to stop but still holds the port (a request that does not finish): end the process.
        try:
            os.kill(old, signal.SIGTERM)
        except OSError:
            pass
        server = bind(args.host, args.port, handler, 5)
    if server is None:
        print(f"端口 {args.port} 已被占用。若是更早启动的审阅服务（本次改动之前的版本无法自动关闭），"
              f"请在它的终端按 Ctrl+C 后重新启动；否则用 --port 换一个端口。", file=sys.stderr)
        return 1
    if old:
        print(f"已关闭此前在端口 {args.port} 上运行的审阅服务（PID {old}）", flush=True)
    server.shutdown_token = secrets.token_urlsafe(32)
    if args.port:
        write_state(state, {"pid": os.getpid(), "host": args.host, "port": server.server_port, "token": server.shutdown_token})
    print(f"审阅界面：http://127.0.0.1:{server.server_port}  数据：{layout.projects}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Before the port is released: a successor can only write its record after binding.
        if args.port:
            clear_state(state)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
