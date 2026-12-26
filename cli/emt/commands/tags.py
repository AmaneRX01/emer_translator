"""Tags administration commands: definitions live in guides.yaml, block tags in the database."""
from pathlib import Path

from emt.errors import ToolError
from emt.validation.common import read_json as read
from emt.documents import guides


def add_parsers(sub):
    tags = sub.add_parser("tags", help="剧情块内容标签").add_subparsers(dest="action", required=True)
    tags.add_parser("list").add_argument("name")
    define = tags.add_parser("define", help="新增或修改标签定义，写入 guides.yaml（JSON：label, kind, route, speakers[], note, binding_policy）")
    define.add_argument("name")
    define.add_argument("tag")
    define.add_argument("--input", type=Path, help="定义 JSON；不给表示删除")
    put = tags.add_parser("set", help="用户设定一块的标签")
    put.add_argument("name")
    put.add_argument("block")
    put.add_argument("--tag", action="append", default=[])
    put.add_argument("--note", default="")
    for action, key, help_text in (("edit-block", "block", "勾选或取消该块的标签"),
                                   ("edit-guides", "tag", "勾选或取消该标签关联的指导")):
        edit = tags.add_parser(action, help=help_text)
        edit.add_argument("name")
        edit.add_argument(key)
        edit.add_argument("--add", action="append", default=[])
        edit.add_argument("--remove", action="append", default=[])


def run(layout, store, args):
    if args.action == "list":
        return {"definitions": guides.tagdefs(store),
                "blocks": {i["key"][10:]: i["data"] for i in store.knowledge_items("blocktags:")}}
    if args.action == "define":
        return guides.put_tag(store, args.tag, None if args.input is None else read(args.input))
    if args.action in ("edit-block", "edit-guides"):
        add, remove = set(args.add), set(args.remove)
        if add & remove:
            raise ToolError("同一项不能同时勾选和取消")
        if args.action == "edit-block":
            return guides.edit_block_tags(store, args.block, add, remove)
        return guides.edit_tag_guides(store, args.tag, add, remove)
    if store.block(args.block) is None:
        raise ToolError(f"没有剧情块 {args.block}")
    unknown = [t for t in args.tag if t not in guides.tagdefs(store)]
    if unknown:
        raise ToolError(f"未定义的标签: {' '.join(unknown)}")
    # Keep the rows a tagger pointed at for tags that stay, and the note unless a new one is given.
    return {"block": args.block, "rev": guides.set_block_tags(store, args.block, args.tag, "user", args.note)}
