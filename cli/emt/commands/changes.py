"""Script patches, knowledge patches, and review work shared by CLI/API."""
from pathlib import Path

from emt.errors import ToolError
from emt.validation.common import read_json


def add_source_parsers(source):
    p = source.add_parser("apply", help="追加剧本增量 JSON {expected,operations,note?}")
    p.add_argument("name")
    p.add_argument("file", type=Path)
    p = source.add_parser("append", help="只增加原文对象，整批只接受 add 操作")
    p.add_argument("name")
    p.add_argument("file", type=Path)
    p = source.add_parser("history", help="原文增量历史")
    p.add_argument("name")
    p.add_argument("--row")
    p = source.add_parser("revert", help="追加一个撤销增量")
    p.add_argument("name")
    p.add_argument("patch", type=int)
    p.add_argument("--expected", required=True)
    p.add_argument("--note", default="")
    p = source.add_parser("impacts", help="增量产生的复核、发现任务")
    p.add_argument("name")
    p = source.add_parser("resolve", help="记录复核结论；不会隐式改变译文、知识或 binding")
    p.add_argument("name")
    p.add_argument("id", type=int)
    p.add_argument("--expected", required=True)
    p.add_argument("--note", required=True)


def payload(args):
    if getattr(args, "file", None):
        data = read_json(args.file)
        if not isinstance(data, dict):
            raise ToolError("增量文件必须是 JSON 对象")
        return data
    return vars(args)


def source_run(store, args):
    from emt.database import source_delta, dependencies
    if args.action == "history":
        return {"token": source_delta.token(store), "patches": source_delta.history(store, args.row)["patches"]}
    if args.action == "impacts":
        return {"items": dependencies.impacts(store)}
    p = payload(args)
    if not isinstance(p.get("expected"), str):
        raise ToolError("提交必须携带当前剧本的 expected token")
    if args.action in ("append", "apply"):
        allowed = {"operations", "expected", "note", "actor", "name", "group", "action"}
        if set(p) - allowed:
            raise ToolError("剧本增量包含未知字段")
        if args.action == "append" and (not isinstance(p.get("operations"), list) or
                any(not isinstance(op, dict) or op.get("op") != "add" for op in p["operations"])):
            raise ToolError("source append 只接受 add 操作")
        result = source_delta.apply(store, p.get("operations"), source_delta.version(store), p.get("actor", "user"), p.get("note", ""),p["expected"])
        return {"token": source_delta.token(store), "patches": result["patches"], "changed": result["changed"]}
    if args.action == "revert":
        result=source_delta.revert(store, args.patch, source_delta.version(store), p.get("actor", "user"), args.note,p["expected"])
        return {"token":source_delta.token(store),"patches":result["patches"],"changed":result["changed"]}
    return dependencies.resolve(store, args.id, source_delta.version(store), args.note, p.get("actor", "user"),expected_token=p["expected"])


def knowledge_run(store, args):
    from emt.database.dependencies import apply_knowledge
    p = payload(args)
    if set(p) - {"key", "data", "body", "expected", "dependencies", "deleted", "actor", "name", "group", "action"}:
        raise ToolError("知识增量包含未知字段")
    return apply_knowledge(store, p.get("key"), p.get("data"), p.get("expected"),
                           p.get("dependencies"), p.get("body"), p.get("deleted", False), p.get("actor", "user"))
