"""CLI and HTTP command dispatch; each module owns one business area.

A run imports only the module that owns its command group."""
from importlib import import_module

from .common import open_store

# Command group -> owning module, in help order. Handlers are the module's ``run`` unless listed.
GROUPS = {
    "project": "projects", "export": "projects", "source": "source", "docs": "documents",
    "unify": "knowledge", "knowledge": "knowledge", "adapt": "adapt", "loop": "loop", "rewrite": "rewrite",
    "guide": "guides", "tags": "tags", "board": "board", "review": "review", "end": "review",
    "translation": "translations", "stages": "harness", "harness": "harness",
}
HANDLERS = {"unify": "unify", "export": "export"}


def _module(name):
    return import_module(f"{__name__}.{name}")


def parser(argv=()):
    """The admin parser; when ``argv`` names a group, only that group's module is loaded."""
    from emt.main import Parser
    result = Parser(prog="python cli/emt.py", description="emer_translator 管理入口（仅限人类与统筹）")
    sub = result.add_subparsers(dest="group", required=True, metavar="命令组")
    group = next((a for a in argv if not a.startswith("-")), None)
    for name in [GROUPS[group]] if group in GROUPS else dict.fromkeys(GROUPS.values()):
        _module(name).add_parsers(sub)
    return result


def run(layout, args):
    if args.group == "project":
        return _module("projects").run(layout, args)
    if args.group == "stages":
        return _module("harness").describe_stages()
    if args.group == "source" and args.action == "check":
        from emt.validation.source import check
        errors, warnings, summary = check(args.directory)
        return {"directory": str(args.directory.resolve()), "passed": not errors, "summary": summary,
                "errors": errors, "warnings": warnings}, 1 if errors else 0
    from emt.consistency.inputs import operation
    handler = getattr(_module(GROUPS[args.group]), HANDLERS.get(args.group, "run"))
    with open_store(layout, args.name) as store:
        return operation(store, handler, layout, store, args)
