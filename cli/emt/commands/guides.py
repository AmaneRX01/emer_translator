"""Translation guidance administration: bodies under guides/ and their routing in guides.yaml."""
from pathlib import Path
from emt.errors import ToolError
from emt.documents import guides


def add_parsers(sub):
    guide = sub.add_parser("guide", help="翻译指导：guides/ 下的正文与 guides.yaml 里的适配（阶段、标签、可见性）").add_subparsers(
        dest="action", required=True)
    guide.add_parser("list", help="全部指导文档，以及还没有适配的正文").add_argument("name")
    guide.add_parser("matrix", help="阶段/角色 × 标签 → 指导文档").add_argument("name")
    show = guide.add_parser("show")
    show.add_argument("name")
    show.add_argument("file", help="guides/ 下去掉 .md 的相对路径，如 voice/emma")
    put = guide.add_parser("set", help="登记或整条替换一份指导的适配；可同时写入正文")
    put.add_argument("name")
    put.add_argument("file")
    put.add_argument("--stage", action="append", required=True, metavar="阶段[.角色]",
                     help="可重复；python cli/emt.py stages 列出阶段与角色")
    put.add_argument("--tag", action="append", metavar="标签", help="可重复；不写表示全部块")
    put.add_argument("--edition", action="append", metavar="版本", help="限 adapt 指导，可重复；不写表示所有版本")
    put.add_argument("--reveal-after", metavar="块", help="该块进入读者视野后才给出；不写表示始终可见")
    put.add_argument("--title", help="缺省取正文第一个 # 标题")
    put.add_argument("--body", type=Path, metavar="文件", help="正文（UTF-8 markdown）；不写则保留现有正文")
    remove = guide.add_parser("remove", help="删除适配与正文")
    remove.add_argument("name")
    remove.add_argument("file")
    preview = guide.add_parser("preview", help="某阶段/角色的 harness 对某块会收到的全部指导")
    preview.add_argument("name")
    preview.add_argument("scope", metavar="阶段[.角色]")
    preview.add_argument("block", nargs="?", help="缺省只看适用于全部块的指导")
    preview.add_argument("--edition", help="预览该改写版本，省略只看通用指导")


def run(layout, store, args):
    if args.action == "list":
        return {"guides": guides.guides(store), "unlisted": guides.unlisted(store), "invalid": guides.invalid(store),
                "returned": sorted(guides.returned(store)), "problems": guides.problems(store)}
    if args.action == "matrix":
        return {"matrix": guides.matrix(store)}
    if args.action == "preview":
        return guides.preview(store, args.scope, args.block, args.edition)
    guides.check_file(args.file)
    if args.action == "show":
        found = next((g for g in guides.guides(store) if g["file"] == args.file), None)
        if found is None:
            raise ToolError(f"没有指导文档 {args.file}")
        return {"path": str(guides.body_path(store, args.file)), **found}
    if args.action == "remove":
        removed = guides.remove_guide(store, args.file)
        guides.settle(store, args.file, "admin")
        return {"file": args.file, "removed": removed}
    body = getattr(args, "text", None)  # the UI sends the body inline
    if body is None and args.body:
        try:
            body = args.body.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise ToolError(f"无法按 UTF-8 读取 {args.body}: {exc}") from exc
    routing = {"stages": args.stage, "tags": "*" if args.tag is None else args.tag,
               "reveal_after": args.reveal_after, "title": args.title, "editions": args.edition}
    path = guides.put_guide(store, args.file, routing, body)
    guides.settle(store, args.file, "admin")  # the user's own write settles a hand-back
    return {"file": args.file, "path": path}
