"""Project files: ``config/`` is the tool's own management state (JSON, written only by the tool); the user's
files are in ``catalog`` and ``guides``. No database overlays, document registry, or DB snapshots."""
from pathlib import Path
import json
import os
import tempfile

from emt.errors import ToolError
from emt.validation.common import read_json as parse_json
from emt.serialization import dumps, digest

CONFIG_KINDS = ("loop", "rewrite", "purify", "adapt")


def root(store):
    """The project folder: the databases are in its ``data/``."""
    return Path(store.path).parent.parent


def read_json(path, default=None):
    if not path.exists():
        return default
    return parse_json(path)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    from emt.consistency.inputs import forget
    forget()


def write_json(path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def config_path(store, key):
    from emt.paths import check_name
    kind, _, name = key.partition(":")
    if kind not in CONFIG_KINDS:
        raise ToolError("此对象不属于文件配置")
    check_name(name, "配置名")
    return root(store) / "config" / kind / f"{name}.json"


def config(store, key):
    from emt.consistency.inputs import memo
    data = memo(store, ("config", key), lambda: read_json(config_path(store, key)))
    if data is None:
        return None
    if not isinstance(data,dict):
        raise ToolError(f"{config_path(store,key)} 必须是 JSON 对象")
    return {"key": key, "data": data, "token": digest(dumps(data))}


def put_config(store, key, data, deleted=False):
    path = config_path(store, key)
    if deleted:
        if not path.exists():
            raise ToolError("配置不存在")
        path.unlink()
        from emt.consistency.inputs import forget
        forget()
        return None
    data = {k: v for k, v in data.items() if k != "knowledge"}
    write_json(path, data)
    return digest(dumps(data))


def project(store):
    from emt.consistency.inputs import memo
    value=memo(store, "project_config", lambda: read_json(root(store) / "config" / "project.json", {}))
    if not isinstance(value,dict):
        raise ToolError("config/project.json 必须是 JSON 对象")
    return value


def put_project(store, values):
    write_json(root(store) / "config" / "project.json", {**project(store), **values})
