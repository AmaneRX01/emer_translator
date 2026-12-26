"""Harness lifecycle and registered stage discovery."""

from emt.errors import ToolError
from emt import stages
from emt.paths import check_name

RUNNERS = ("claude", "codex")


def add_parsers(sub):
    sub.add_parser("stages", help="列出已注册阶段及其命令")
    harness = sub.add_parser("harness", help="harness 工作目录").add_subparsers(dest="action", required=True)
    create = harness.add_parser("create", help="生成并登记一个 harness 工作目录")
    create.add_argument("name", help="项目")
    create.add_argument("stage")
    create.add_argument("--id", dest="hid", help="目录名为 harness-<id>；缺省为项目内下一个序号")
    create.add_argument("--runner", action="append", choices=RUNNERS, help="可重复；缺省全部")
    create.add_argument("--role", help="多角色阶段须指定角色（见 stages）")
    create.add_argument("--block", dest="scope", action="append", help="限定阅读/规则任务块，可重复；缺省覆盖全作及之后追加的块")
    create.add_argument("--from", dest="origin", metavar="harness",
                        help="延续哪个前一阶段 harness 的成果（阶段要求时必填，如 rules 延续 reading）")
    harness.add_parser("list", help="列出 harness").add_argument("name")
    terms = harness.add_parser("term-substitution", help="为指定初翻通道启用或停用共享词表（默认停用）")
    terms.add_argument("name")
    terms.add_argument("hid")
    terms.add_argument("state", choices=("on", "off"))
    for action, text in (("verify", "核对生成文件与 prompt 是否被改动或过期"),
                         ("refresh", "按当前 prompt 与模板重新生成运行器文件（不动 harness 自己的草稿）")):
        a = harness.add_parser(action, help=text)
        a.add_argument("name")
        a.add_argument("hid", nargs="*", help="缺省为全部")
    for action, text in (("disable", "停用：阶段命令拒绝执行"), ("enable", "重新启用"),
                         ("remove", "归档目录并删除登记（仅限没有提交、审阅、译文、标记、讨论记录，"
                                    "且未被计划或其他 harness 的 --from 引用的 harness）")):
        a = harness.add_parser(action, help=text)
        a.add_argument("name")
        a.add_argument("hid")


def run(layout, store, args):
    name = args.name
    import harness_gen
    action = args.action
    if action == "create":
        from emt.database.project_lock import locked
        with locked(store.path):
            stage = stages.get(args.stage).as_role(args.role)
            hid = args.hid or next_id(store)
            data = {"role": args.role} if args.role else {}
            if getattr(args, "scope", None):
                if stage.name not in ("reading", "rules") or any(store.block(b) is None for b in args.scope):
                    raise ToolError("--block 只用于阅读/规则阶段，且必须指定有效块")
                data["scope"] = list(dict.fromkeys(args.scope))
            if stage.continues:
                origin = store.harness(args.origin) if args.origin else None
                if origin is None or origin["stage"] != stage.continues:
                    raise ToolError(f"阶段 {stage.name} 须用 --from 指定一个 {stage.continues} 阶段的 harness")
                data["from"] = origin["id"]
            elif args.origin:
                raise ToolError(f"阶段 {stage.name} 不延续其他阶段，不接受 --from")
            return harness_gen.create(layout, store, name, stage, check_name(hid, "harness id"),
                                      sorted(set(args.runner or RUNNERS)), data)
    if action == "list":
        return [{**{k: h[k] for k in ("id", "status", "runners", "path")}, "stage": stages.for_harness(h).name,
                 "role": h["data"].get("role"), "from": h["data"].get("from"),
                 **({"term_substitution": h["data"].get("term_substitution", False)}
                    if h["stage"] == "translate" else {})} for h in store.harnesses()]
    if action in ("verify", "refresh"):
        regs = [get(store, hid) for hid in args.hid] if args.hid else store.harnesses()
        call = harness_gen.verify if action == "verify" else harness_gen.refresh
        result = {h["id"]: call(layout, store, name, h) for h in regs}
        if action == "verify":
            return result, 1 if any(result.values()) else 0
        return result
    if action == "term-substitution":
        from emt.database.project_lock import locked
        with locked(store.path):
            reg = get(store, args.hid)
            if reg["stage"] != "translate":
                raise ToolError("请选择第五阶段的翻译通道")
            enabled = args.state == "on"
            if reg["data"].get("term_substitution", False) != enabled:
                store.update_harness(args.hid, data={**reg["data"], "term_substitution": enabled})
            return {"id": args.hid, "term_substitution": enabled}
    reg = get(store, args.hid)
    if action in ("disable", "enable"):
        store.update_harness(reg["id"], status="disabled" if action == "disable" else "active")
        return {"id": reg["id"], "status": store.harness(reg["id"])["status"]}
    return harness_gen.remove(layout, store, name, reg)


def get(store, hid):
    reg = store.harness(hid)
    if reg is None:
        raise ToolError(f"没有登记 harness {hid}")
    return reg


def next_id(store):
    """Harness ids are unique within a project, across stages."""
    taken = {h["id"] for h in store.harnesses()}
    return next(str(n) for n in range(1, 10000) if str(n) not in taken)


def describe_stages():
    return {name: {"folder": s.folder, "title": s.title,
                   **({"roles": {r: {"command": f"./{v.command}.py", "title": v.title, "commands": list(v.commands)}
                                 for r, v in s.roles.items()}} if s.roles else
                      {"command": f"./{s.command}.py", "commands": list(s.commands), "submit_kinds": sorted(s.kinds)})}
            for name, s in stages.registry().items()}
