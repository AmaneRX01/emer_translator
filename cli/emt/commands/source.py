"""Source admission and append-only script changes."""
from pathlib import Path
from emt.errors import ToolError

def add_parsers(sub):
    source = sub.add_parser("source", help="原文").add_subparsers(dest="action", required=True)
    source.add_parser("check", help="只校验输入目录是否符合 INPUT.md，不导入").add_argument("directory", type=Path)
    imp = source.add_parser("import", help="校验后把输入目录复制到项目 source/ 并入库（不修改原目录）")
    imp.add_argument("name")
    imp.add_argument("directory", type=Path)
    terms = source.add_parser("translation-terms", help="按项目语言对查看共享词表，或按读取时的 token 更新共享 YAML")
    terms.add_argument("name")
    terms.add_argument("--file", type=Path, help="包含 source、alias、target 的 JSON 数组")
    terms.add_argument("--expected", help="读取词表时的 token")
    loc = source.add_parser("translation-terms-location", help="查看或切换工作区共享词表文件")
    loc.add_argument("name")
    loc.add_argument("--path", help="YAML 文件路径，留空字符串恢复工作区默认值")
    loc.add_argument("--expected", help="切换前的位置")
    from .changes import add_source_parsers
    add_source_parsers(source)


def run(layout, store, args):
    if args.action == "translation-terms-location":
        from emt.documents import term_table
        if args.path is None:
            return term_table.location(store.project_dir)
        return term_table.select_path(store, args.path, args.expected)
    if args.action == "translation-terms":
        from emt.documents import term_table
        from emt.validation.common import read_json
        if hasattr(args, "entries"):
            return term_table.save(store, args.entries, args.expected)
        if args.file is not None:
            return term_table.save(store, read_json(args.file), args.expected)
        return term_table.settings(store)
    if args.action == "import":
        return import_source(layout, store, args.name, args.directory)
    from .changes import source_run
    return source_run(store, args)


def import_source(layout, store, name, directory):
    """Validate once, retain the input package, and admit the same parsed source."""
    import shutil
    from emt.validation.source import Source
    origin = Path(directory).resolve()
    target = layout.project(name) / "source"
    if store.source_imported():
        incoming_source = Source(origin)
        changed = store.replace_source(incoming_source)
        return {"imported_from": str(origin), "baseline_source": str(target), "source_signature": changed,
                "blocks": len(incoming_source.blocks), "rows": incoming_source.row_count,
                "warnings": incoming_source.report.warnings}
    incoming = target.with_name("source.incoming")
    if not origin.is_dir():
        raise ToolError(f"不是目录: {origin}")
    shutil.rmtree(incoming, ignore_errors=True)
    shutil.copytree(origin, incoming)
    try:
        incoming_source = Source(incoming)
        replaced = len(store.artifacts(content=False))
        version = store.replace_source(incoming_source)
    except BaseException:
        shutil.rmtree(incoming, ignore_errors=True)
        raise
    shutil.rmtree(target, ignore_errors=True)
    incoming.rename(target)
    return {"imported_from": str(origin), "copied_to": str(target), "source_signature": version,
            "blocks": len(incoming_source.blocks), "rows": incoming_source.row_count, "warnings": incoming_source.report.warnings,
            "existing_artifacts": replaced}
