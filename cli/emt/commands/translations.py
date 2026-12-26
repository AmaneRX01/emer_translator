"""Language-scoped sentence workflow commands shared by CLI and HTTP API."""
from emt.database import translations


def add_parsers(sub):
    group = sub.add_parser("translation", help="逐句译文：独立阶段、一致性及历史").add_subparsers(dest="action", required=True)
    for action in ("get", "history", "list", "submit"):
        p = group.add_parser(action)
        p.add_argument("name")
        p.add_argument("--language", help="目标语言；缺省为项目默认语言")
        if action in ("get", "history", "submit"):
            p.add_argument("row")
        if action == "list":
            p.add_argument("--block")
        if action == "submit":
            p.add_argument("--note", default="")
            p.add_argument("--phase", choices=translations.PHASES, required=True)
            p.add_argument("--expected", required=True, help="本句当前 token")
            p.add_argument("--expected-inputs", required=True, help="所选阶段的 inputs 摘要")
            how = p.add_mutually_exclusive_group(required=True)
            how.add_argument("--body", help="译文")
            how.add_argument("--use", type=int, help="本句、本语言的候选 text ID")
            p.add_argument("--actor", default="user")
            p.add_argument("--origin", choices=("human", "machine"), default="human")


def run(layout, store, args):
    if args.action == "get":
        return translations.get(store, args.row, args.language)
    if args.action == "history":
        return {"revisions": translations.history(store, args.row, args.language)}
    if args.action == "list":
        return {"rows": translations.list_rows(store, args.language, args.block)}
    return translations.submit(store,args.row,args.phase,args.expected,expected_inputs=args.expected_inputs,
                               language=args.language,body=args.body,use=args.use,actor=args.actor,origin=args.origin,
                               note=args.note,dependencies=getattr(args,"dependencies",None))
