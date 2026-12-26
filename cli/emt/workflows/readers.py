"""Plan isolated reading sessions from the source's declared visibility."""
from emt.consistency.inputs import memo, nearest_history
from emt.errors import ToolError
from emt.consistency.status import visibility_problems

CONTEXT_BLOCKS = 3
LIST_BLOCKS = 8


def source_blocks(store):
    return memo(store, "source_blocks_by_id", lambda: {b["id"]: b for b in memo(store, "source_blocks", store.blocks)})


def plan_paths(store, scope=None, scope_label="审阅范围"):
    source = source_blocks(store)
    selected = frozenset(source if scope is None else set(scope) & source.keys())
    paths, problems = memo(store, ("reader.paths", selected, scope_label),
                           lambda: _plan_paths(store, source, selected, scope_label))
    return [{**p, "blocks": list(p["blocks"])} for p in paths], list(problems)


def _plan_paths(store, source, selected, scope_label):
    editions = {source[bid].get("edition") for bid in selected}
    problems = visibility_problems(store, editions)
    order = {bid: i for i, bid in enumerate(source)}
    horizons = {bid: set(b.get("visible") or []) for bid, b in source.items() if bid in selected}
    for bid, seen in horizons.items():
        if missing := seen - selected:
            problems.append(f"{bid} 的{scope_label}缺少可见前文：{'、'.join(sorted(missing))}")
    if problems:
        return [], problems

    # A session can keep reading only when its entire memory is visible from the next block.
    previous = {}
    for bid, seen in horizons.items():
        if seen:
            last = max(seen, key=order.__getitem__)
            if len(horizons[last]) + 1 == len(seen):  # closure already guarantees the subset
                previous[bid] = last
    successors = {}
    for bid, before in previous.items():
        successors.setdefault(before, []).append(bid)
    paths = {}
    owners = {}
    for tip in horizons:
        before = previous.get(tip)
        head = owners[before] if before is not None and len(successors[before]) == 1 else tip
        owners[tip] = head
        paths.setdefault(head, []).append(tip)
    result = []
    for path in paths.values():
        tip = source[path[-1]]
        # Every block starts at most one path, so its first block names it.
        result.append({"id": f"path-{path[0]}", "edition": tip.get("edition"),
                       "route": tip.get("route"), "blocks": path})
    return result, []


def with_progress(store, paths, done):
    source = source_blocks(store)
    order = {bid: i for i, bid in enumerate(source)}
    result = []
    for path in paths:
        remaining = [bid for bid in path["blocks"] if bid not in done]
        target = remaining[0] if remaining else None
        waiting = sorted((bid for bid in (source[target].get("visible") or []) if bid not in done),
                         key=lambda b: order.get(b, len(order))) if target else []
        result.append({**path, "next": target, "waiting_for": waiting, "remaining": len(remaining)})
    return result


def checked_paths(store, scope, scope_label="审阅范围"):
    paths, problems = plan_paths(store, scope, scope_label)
    if problems:
        raise ToolError("请先处理阅读计划的问题：\n" + "\n".join(problems))
    return paths


def selected_path(paths, path_id):
    path = next((path for path in paths if path["id"] == path_id), None)
    if path is None:
        raise ToolError("路径不在本 harness 的阅读计划中，请重新查看 plan")
    return path


def require_block(blocks, block):
    if block not in blocks:
        raise ToolError(f"{block} 不在本阅读任务范围内")


def path_arg(parser):
    parser.add_argument("--path", help="plan 分配给本子会话的路径 ID")


def list_args(parser):
    parser.add_argument("--all", action="store_true", help="展开长列表中的全部块号")


def block_list(ids, full=False):
    if full or len(ids) <= LIST_BLOCKS:
        return " ".join(ids)
    return f"{ids[0]} … {ids[-1]}（共 {len(ids)} 块）"


def plan_lines(data):
    full = data.get("all", False)
    compact = False
    for path in data["paths"]:
        blocks, waiting = path["blocks"], path["waiting_for"]
        if max(len(blocks), len(waiting)) > LIST_BLOCKS:
            compact = True
        progress = f"下一块 {path['next']} | 剩余 {path['remaining']}" if path["next"] else "已交齐"
        extra = f" | 等待前文梗概 {block_list(waiting, full)}" if waiting else ""
        yield f"{path['id']} | 块 {block_list(blocks, full)} | {progress}{extra}"
    if compact and not full:
        yield "plan --all 展开全部块号"
    for problem in data["problems"]:
        yield f"问题：{problem}"


def context_args(parser):
    parser.add_argument("block", help="目标块 ID")
    path_arg(parser)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all", action="store_true", help="恢复会话时取全部可见前文")
    scope.add_argument("--since", metavar="已读块", help="只补充该块及其视野以外的可见前文")


def context(store, args, earlier, summaries, *, show_missing=True):
    """A stateless catch-up: different sessions may share one harness and finish branches out of order."""
    available = [b for b in earlier if b in summaries]
    result = {"block": args.block, "missing": [b for b in earlier if b not in summaries] if show_missing else []}
    if args.since is not None:
        if args.since not in available:
            raise ToolError(f"--since 须指定 {args.block} 可见且已交梗概的前文块")
        known = set(source_blocks(store)[args.since].get("visible") or []) | {args.since}
        available = [b for b in available if b not in known]
        result["since"] = args.since
    elif not args.all and len(available) > CONTEXT_BLOCKS:
        recent = nearest_history(store, args.block, available, CONTEXT_BLOCKS)
        result["omitted"] = len(available) - len(recent)
        available = recent
    result["summaries"] = [{"block": b, "summary": summaries[b]} for b in available]
    return result


def context_text(data):
    lines = [f"{item['block']} | {item['summary']}" for item in data["summaries"]]
    if data.get("omitted"):
        lines.append(f"另有 {data['omitted']} 块，--all 查看全部")
    if data["missing"]:
        lines.append(f"等待可见前文梗概：{' '.join(data['missing'])}")
    return "\n".join(lines) or ("（无新增梗概）" if "since" in data else "（没有可见的已提交梗概）")
