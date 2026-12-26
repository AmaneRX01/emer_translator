"""Database lifecycle, project status and artifact export."""
import json
from pathlib import Path

from .common import open_store


def add_parsers(sub):
    project = sub.add_parser("project", help="项目").add_subparsers(dest="action", required=True)
    init = project.add_parser("init", help="创建项目数据库")
    init.add_argument("name")
    init.add_argument("--source-language", default="ja")
    init.add_argument("--target-language", default="zh-Hans")
    project.add_parser("list", help="列出项目")
    project.add_parser("status", help="项目概况").add_argument("name")
    project.add_parser("events", help="查看项目操作记录").add_argument("name")

    export = sub.add_parser("export", help="导出最新产物为 JSON")
    export.add_argument("name")
    export.add_argument("--kind")
    export.add_argument("--harness")
    export.add_argument("--out", type=Path, required=True)


def run(layout, args):
    if args.action == "list":
        return layout.project_names()
    with open_store(layout, args.name, create=args.action == "init") as store:
        if args.action == "init":
            store.init_meta({"name": args.name, "source_language": args.source_language,
                             "target_language": args.target_language})
            with store.tx("admin", "binding.enable", args.name) as conn:
                conn.execute("INSERT INTO meta VALUES ('binding_review_required', 'true')")
            return {"created": str(store.path)}
        if args.action == "events":
            return [{**dict(row), "data": json.loads(row["data"])}
                    for row in store.conn.execute("SELECT * FROM event ORDER BY seq")]
        from emt.database.source_delta import token
        meta = {**store.meta(), **({"source_signature": token(store)} if store.source_imported() else {})}
        return {"meta": meta, "blocks": len(store.blocks()), "harnesses": store.harnesses(),
                "artifacts": len(store.artifacts(content=False)), "change_seq": store.latest_seq()}


def export(layout, store, args):
    items = store.artifacts(args.harness, args.kind)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exported": len(items), "out": str(args.out.resolve())}
