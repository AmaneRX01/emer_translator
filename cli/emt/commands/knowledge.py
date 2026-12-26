"""Shared knowledge and user rulings."""
from pathlib import Path

from emt.errors import ToolError
from emt.validation import knowledge as knowledge_validation


def add_parsers(sub):
    unify = sub.add_parser("unify", help="第四阶段：用户裁决统筹提出的问题").add_subparsers(dest="action", required=True)
    unify.add_parser("questions", help="列出待裁决问题与裁定状态").add_argument("name")
    answer = unify.add_parser("answer", help="裁定一个问题：选一个选项、写自定义裁定，或暂列未决")
    answer.add_argument("name")
    answer.add_argument("question")
    how = answer.add_mutually_exclusive_group(required=True)
    how.add_argument("--option", help="选定的选项 id")
    how.add_argument("--text", help="自定义裁定内容")
    how.add_argument("--unresolved", action="store_true", help="暂列未决")
    answer.add_argument("--note", default="", help="补充说明（选选项时附在裁定内容之后）")

    know = sub.add_parser("knowledge", help="当前共享知识").add_subparsers(dest="action", required=True)
    for action in ("status", "list", "check"):
        know.add_parser(action).add_argument("name")
    kp = know.add_parser("apply", help="追加数据库知识记录及内容依赖")
    kp.add_argument("name")
    kp.add_argument("file", type=Path)


def unify(layout, store, args):
    from emt.stages import unification
    if args.action == "questions":
        return {"questions": unification.questions(store)}
    question = store.knowledge_item(f"question:{args.question}")
    if question is None:
        raise ToolError(f"没有问题 {args.question}")
    q = question["data"]
    option = None
    if args.option:
        option = next((o for o in q["options"] if o["id"] == args.option), None)
        if option is None:
            raise ToolError(f"问题 {args.question} 没有选项 {args.option}；可选：{', '.join(o['id'] for o in q['options'])}")
    category = "unresolved" if args.unresolved else "user_ruling"
    reason = (option["text"] + (f"\n{args.note}" if args.note else "") if option else
              args.text if args.text else args.note or "用户暂列未决")
    candidates = [{"source": c["source"]} for c in q.get("candidates", []) if isinstance(c, dict)]
    candidates += [{"source": s} for o in q["options"] for s in o.get("sources", [])]
    seen, unique = set(), []
    for c in candidates:
        if c["source"] not in seen:
            seen.add(c["source"])
            unique.append(c)
    record = {"category": category, "sources": option.get("sources", []) if option else [], "candidates": unique,
              "reason": reason, "question": args.question, "option": args.option}
    written = []
    old = unification.answers(store, args.question)
    products = q["products"] or [None]
    for i, product in enumerate(products):
        key = f"ruling:q.{args.question}.{i}"
        store.put_knowledge(key, None, {**record, "product": product}, actor="user")
        written.append(key)
    for stale in set(f"ruling:{n}" for n in old) - set(written):
        store.put_knowledge(stale, None, store.knowledge_item(stale)["data"], deleted=True, actor="user")
    return {"question": args.question, "category": category, "rulings": written}


def run(layout, store, args):
    if args.action == "apply":
        from .changes import knowledge_run
        return knowledge_run(store, args)
    return inspect(store, args)


def inspect(store, args):
    from types import SimpleNamespace
    from emt.knowledge import service as knowledge
    from emt.consistency.inputs import input_signature
    if args.action == "status":
        return knowledge.status(store)
    if args.action == "list":
        return {"items": [{"key":i["key"],"data":i["data"],"token":input_signature(store,"knowledge",i["key"])}
                          for i in store.knowledge_items() if i["key"].split(":")[0] in knowledge.KINDS]}
    problems=knowledge_validation.validate(SimpleNamespace(store=store))
    return {"consistent":not problems,"problems":problems}
