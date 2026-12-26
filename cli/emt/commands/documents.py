"""User file discovery."""

def add_parsers(sub):
    docs_cmd = sub.add_parser("docs", help="用户文件：projects/<项目>/ 下的 meta/（背景资料）与 guides/（翻译指导），直接编辑文件")
    docs_cmd.add_subparsers(dest="action", required=True).add_parser("list", help="列出文件").add_argument("name")


def run(layout, store, args):
    from emt.documents import catalog as docs, guides
    return {"root": str(docs.root(store)),
            "meta": sorted(docs.meta(store)),
            "guides": [g["file"] for g in guides.guides(store)],
            "unlisted": guides.unlisted(store)}
