"""Board administration commands."""
from emt.errors import ToolError
from emt.database import records
from emt.errors import Conflict
COORDINATOR = "coordinator"


def add_parsers(sub):
    board = sub.add_parser("board", help="审核区").add_subparsers(dest="action", required=True)
    board.add_parser("list").add_argument("name")
    show = board.add_parser("show")
    show.add_argument("name")
    show.add_argument("id", type=int)
    add = board.add_parser("add", help="用户新增条目")
    add.add_argument("name")
    add.add_argument("--block", required=True)
    add.add_argument("--title", required=True)
    add.add_argument("--body", required=True)
    add.add_argument("--kind", choices=("question", "issue", "proposal"), default="proposal")
    add.add_argument("--blocking", action="store_true")
    edit = board.add_parser("edit", help="用户修改条目（须带当前 rev）")
    edit.add_argument("name")
    edit.add_argument("id", type=int)
    edit.add_argument("--rev", type=int, required=True)
    for field in ("title", "body", "resolution"):
        edit.add_argument(f"--{field}")
    edit.add_argument("--status", choices=("open", "resolved", "dismissed"))
    edit.add_argument("--blocking", choices=("yes", "no"))
    rep = board.add_parser("reply", help="以用户身份回复")
    rep.add_argument("name")
    rep.add_argument("id", type=int)
    rep.add_argument("text")
    prop = board.add_parser("propose", help="统筹：提议有结论条目的共识去向")
    prop.add_argument("name")
    prop.add_argument("id", type=int)
    prop.add_argument("--target", required=True, choices=("consistency", "guide", "world", "meta", "local"))
    prop.add_argument("--proposal", required=True)
    prop.add_argument("--scope", default="all")
    dec = board.add_parser("decide", help="用户：审批去向提议")
    dec.add_argument("name")
    dec.add_argument("id", type=int)
    dec.add_argument("decision", choices=("approve", "request", "local", "reject"))
    dec.add_argument("--rev", type=int, required=True)
    dec.add_argument("--target", choices=("consistency", "guide", "world", "meta"))
    dec.add_argument("--scope")
    dec.add_argument("--proposal")
    dec.add_argument("--note", default="")
    done = board.add_parser("done", help="统筹：已按批准写入共享知识并更新后，登记落实")
    done.add_argument("name")
    done.add_argument("id", type=int)
    done.add_argument("--note", default="")


def run(layout, store, args):
    if args.action == "list":
        return {"items": records.board_items(store)}
    if args.action == "show":
        return {**records.board_item(store, args.id), "thread": records.board_messages(store, args.id)}
    if args.action == "add":
        if store.block(args.block) is None:
            raise ToolError(f"没有剧情块 {args.block}")
        return {"id": records.board_add(store, "translate", f"block:{args.block}", args.kind, args.title, args.body,
                                        "user", args.blocking, actor="user")}
    if args.action == "edit":
        changes = {k: getattr(args, k) for k in ("title", "body", "resolution", "status") if getattr(args, k) is not None}
        if args.blocking is not None:
            changes["blocking"] = args.blocking == "yes"
        return records.board_edit(store, args.id, args.rev, changes, "user")
    if args.action == "reply":
        records.board_message(store, args.id, "user", "reply", args.text, actor="user")
        return {"id": args.id, "replied": True}
    item = records.board_item(store, args.id)
    data = dict(item["data"])
    persist = dict(data.get("persist") or {})
    if args.action == "propose":
        if item["status"] != "resolved":
            raise ToolError("只能为已有用户结论的条目提议去向")
        persist = {"state": "local" if args.target == "local" else "proposed", "target": args.target,
                   "proposal": args.proposal, "scope": args.scope, "by": COORDINATOR, "item_signature": records.board_signature(item)}
        actor = f"harness:{COORDINATOR}"
    elif args.action == "decide":
        if args.rev != item["rev"]:
            raise Conflict(f"条目 {args.id} 已被修改（当前 rev {item['rev']}），请刷新后再审批")
        if args.decision == "request":
            if not args.target or not args.proposal:
                raise ToolError("request 须写 --target 与 --proposal")
            persist = {"target": args.target, "proposal": args.proposal, "scope": args.scope or "all"}
        elif persist.get("state") != "proposed" and args.decision != "local":
            raise ToolError("没有待审批的提议")
        if args.proposal and args.decision == "approve":
            persist["proposal"] = args.proposal
        state = {"approve": "approved", "request": "approved", "local": "local", "reject": "pending"}[args.decision]
        persist.update(state=state, decided_by="user", note=args.note, item_signature=records.board_signature(item))
        actor = "user"
    else:
        if persist.get("state") != "approved" or persist.get("item_signature") != records.board_signature(item):
            raise ToolError("只有用户已批准、且条目未再修改的去向才能登记落实")
        persist.update(state="done", done_note=args.note)
        actor = f"harness:{COORDINATOR}"
    data["persist"] = persist
    records.board_set_data(store, args.id, data, actor)
    return {"id": args.id, "persist": persist}
