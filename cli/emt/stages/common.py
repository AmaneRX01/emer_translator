"""Commands shared by stages. A stage picks the ones it opens; unpicked ones do not exist for it."""
from __future__ import annotations

from collections import Counter
import json

from emt.errors import ToolError
from emt.documents.files import project as project_settings
from emt.validation.common import read_json
from emt.database.store import ALL, ORIGINAL_BLOCK
from emt.stages import Command

PAGE_SIZE = 20


def positive(value):
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n <= 0:
        raise ToolError("页码和每页条数须为正整数")
    return n


def page_args(parser, *, allow_all=False):
    parser.add_argument("--page", type=positive, default=1, help="页码，从 1 开始")
    parser.add_argument("--limit", type=positive, default=PAGE_SIZE, help=f"每页条数，默认 {PAGE_SIZE}")
    if allow_all:
        parser.add_argument("--all", action="store_true", help="一次显示全部匹配项")


def page_offset(args):
    return (args.page - 1) * args.limit


def next_page(args):
    limit = f" --limit {args.limit}" if args.limit != PAGE_SIZE else ""
    return f"下一页：--page {args.page + 1}{limit}"


def page(items, args):
    """Slice after filtering and keep the next command's page size explicit when non-default."""
    if args.all:
        if args.page != 1 or args.limit != PAGE_SIZE:
            raise ToolError("--all 不与分页参数合用")
        return items, ""
    start = page_offset(args)
    if start and start >= len(items):
        raise ToolError(f"页码超出范围，共 {len(items)} 条")
    end = start + args.limit
    hint = f"共 {len(items)} 条，{next_page(args)}" if end < len(items) else ""
    return items[start:end], hint


def prompt_values(store, stage, harness, project, language=None):
    """The values a stage's prompts are rendered with."""
    settings = project_settings(store)
    return {"command": f"python ./{stage.command}.py", "stage": stage.name, "title": stage.title,
            "role": stage.role or "", "skill_name": stage.skill_name, "harness": harness or "", "project": project,
            "source_language": settings.get("source_language", ""),
            "target_language": language or settings.get("target_language", ""), **stage.settings}


def source_blocks(ctx):
    """The blocks a stage looks at, in play order: the original work only when ``stage.originals_only``."""
    return ctx.store.blocks(None if ctx.stage.originals_only else ALL)


def _rows_sql(ctx):
    """FROM/WHERE for the active rows a stage looks at (``r``: row, ``b``: block)."""
    return ("FROM row r JOIN block b ON b.id = r.block WHERE r.active AND b.active"
            + (f" AND r.block IN (SELECT id FROM block WHERE active AND {ORIGINAL_BLOCK})" if ctx.stage.originals_only else ""))


def blocks(ctx, args):
    return {"blocks": [{k: b.get(k) for k in ("id", "chapter", "title", "kind", "route", "row_count")}
                       for b in source_blocks(ctx)]}


def blocks_text(data):
    return "\n".join(f"{b['id']} | {b['chapter'] or '-'} | {b['title'] or ''} | {b['row_count']} 行"
                     for b in data["blocks"])


def speaker_name(speakers, row):
    if row.get("speaker_name"):
        return row["speaker_name"]
    sid = row.get("speaker_id")
    if sid is None:
        return "无名牌"
    entry = speakers.get(sid, {})
    return entry.get("name") or ("无名牌" if entry.get("blank") else sid)


def block(ctx, args):
    data = ctx.store.block(args.block)
    if data is None or ctx.stage.originals_only and data.get("edition"):
        raise ToolError(f"没有剧情块 {args.block}")
    speakers = ctx.store.speakers()
    rows = [{**r, "speaker_name": speaker_name(speakers, r)} for r in ctx.store.rows(args.block)]
    return {"block": data, "rows": rows}


def _scalar(value):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value) if value != "" else "（空）"


def _flat(value):
    return not isinstance(value, dict) and not (isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value))


def _inline(value):
    if isinstance(value, list):
        return "、".join(map(_scalar, value)) or "（无）"
    return _scalar(value)


def _pad(line):
    return "  " + line if line else line


def _lines(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and "\n" in item:
                yield f"{key}:"
                yield from (_pad(line) for line in item.split("\n"))
            elif _flat(item):
                yield f"{key}: {_inline(item)}"
            else:
                yield f"{key}:"
                yield from (_pad(line) for line in _lines(item))
    elif isinstance(value, list):
        for item in value:
            sub = _inline(item).split("\n") if _flat(item) else list(_lines(item)) or ["（无）"]
            yield "- " + sub[0]
            yield from (_pad(line) for line in sub[1:])
    else:
        yield from _inline(value).split("\n")


def plain(value):
    """Indented ``key: value`` text for structured data that has no dedicated layout; never JSON."""
    if isinstance(value, str):
        return value
    return "\n".join(_lines(value)) or "（无）"


def indented(text, pad="    "):
    return "\n".join(pad + line if line else line for line in text.split("\n"))


def annotated_text(row):
    """Insert voice labels at segment boundaries, preserving the source (including newlines) once."""
    text = row["text"]
    if not row.get("segments"):
        return text
    parts = []
    for seg in row["segments"]:
        # An omitted id inherits the row's speaker. An explicit null is an unknown speaker.
        sid = seg.get("speaker_id", row.get("speaker_id"))
        name = f" | {seg['speaker_name']}" if seg.get("speaker_name") else ""
        part = text[seg["start"]:seg["end"]]
        label = f"[分段 {seg['type']} | {sid or '-'}{name}]"
        parts.append(label + ("" if part.startswith("\n") else " ") + part)
    return "".join(parts)


def format_row(row):
    lines = annotated_text(row).split("\n")
    head = f"{row['id']} | {row['type']} | {row.get('speaker_id') or '-'} | {row['speaker_name']} | {lines[0]}"
    return "\n".join([head, *(f"    {line}" for line in lines[1:])])


def row_lines(row):
    """A row with the annotations a reader of the source needs: context-only, continuation, segments, voice."""
    yield format_row(row)
    if not row.get("translatable", True):
        yield "    [仅作上下文]"
    if row.get("continuation_of"):
        yield f"    [续接 {row['continuation_of']}]"
    if row.get("voice"):
        yield f"    [语音 {row['voice']}]"
    if row.get("derived_from"):
        yield f"    [改写自 {' '.join(row['derived_from'])}]"


def block_head(b):
    return f"# {b['id']} {b.get('title') or ''}（章 {b.get('chapter') or '-'}，{b['row_count']} 行）"


def block_text(data):
    """A block's rows, for reading in order."""
    return "\n".join([block_head(data["block"]), *(line for r in data["rows"] for line in row_lines(r))])


def block_detail_text(data):
    """A block's rows with its structure: order, kind, route, entry, edition and the full visible horizon."""
    b = data["block"]
    facts = [f"顺序 {b.get('order')}", f"类型 {b.get('kind') or 'main'}", f"路线 {b.get('route') or '-'}"]
    if b.get("entry"):
        facts.append("独立入口")
    if b.get("edition"):
        facts.append(f"改写版本 {b['edition']}")
    if b.get("derived_from"):
        facts.append(f"改写自 {' '.join(b['derived_from'])}")
    visible = b.get("visible") or []
    lines = [block_head(b), " | ".join(facts),
             f"视野（{len(visible)} 块）：" + (" ".join(visible) or "（无）")]
    return "\n".join([*lines, *(line for r in data["rows"] for line in row_lines(r))])


def block_args(parser):
    parser.add_argument("block", help="剧情块 id")


def horizon(ctx, bid):
    """Blocks a reader at ``bid`` has seen, in play order, ``bid`` last."""
    block = ctx.store.block(bid)
    if block is None:
        raise ToolError(f"没有剧情块 {bid}")
    seen = set(block.get("visible") or []) | {bid}
    from emt.consistency.inputs import memo
    return [b["id"] for b in memo(ctx.store, "source_blocks", ctx.store.blocks) if b["id"] in seen]


def search(ctx, args, *, scope=None):
    if scope is None and getattr(args, "at", None):
        scope = horizon(ctx, args.at)
    hits = ctx.store.search(args.text, blocks=scope, limit=args.limit + 1, offset=page_offset(args),
                            originals=ctx.stage.originals_only)
    return search_page(ctx, args, hits)


def search_page(ctx, args, hits, *, speakers=None):
    """All search paths fetch one extra match. Exactly one full page isn't a truncation."""
    if speakers is None:
        speakers = ctx.store.speakers()
    result = {"query": args.text, "at": args.at,
              "hits": [{**r, "speaker_name": speaker_name(speakers, r)} for r in hits[:args.limit]],
              "truncated": len(hits) > args.limit}
    if result["truncated"]:
        result["next"] = next_page(args)
    return result


def search_args(parser):
    parser.add_argument("text", help="在原文中查找的字面文字")
    parser.add_argument("--at", metavar="块", help="只在该块的玩家视野内查找（已读过的块与本块）")
    page_args(parser)


def meta(ctx, args):
    from emt.documents import catalog as docs
    return {"documents": [{"doc": k, "body": v} for k, v in docs.meta(ctx.store).items()]}


def meta_text(data):
    return "\n\n".join(f"## {d['doc']}\n\n{d['body'].rstrip()}" for d in data["documents"]) or "（没有基础资料）"


def search_text(data):
    lines = [f"[{r['block']}] " + format_row(r) for r in data["hits"]]
    if data["truncated"]:
        lines.append(data["next"])
    return "\n".join(lines) or "（无结果）"


def submission_path(ctx, name):
    """Submissions are read only from the harness's own directory."""
    path = (ctx.dir / name).resolve()
    if not path.is_relative_to(ctx.dir):
        raise ToolError("只能提交本工作目录内的文件")
    return path


def read_submission(ctx, name):
    return read_json(submission_path(ctx, name))


def read_text_submission(ctx, name):
    try:
        return submission_path(ctx, name).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ToolError(f"无法按 UTF-8 读取 {name}: {exc}") from exc


def submit(ctx, args):
    from emt.database.project_lock import locked
    if args.kind not in ctx.stage.kinds:
        raise ToolError(f"本阶段不接受 {args.kind}；可提交：{', '.join(sorted(ctx.stage.kinds))}")
    content = read_submission(ctx, args.file)
    with locked(ctx.store.path):
        return submit_content(ctx, args.kind, content)


def submit_content(ctx, kind, content):
    """Validate and record a submission while the caller holds the project lock."""
    key, problems = ctx.stage.kinds[kind](ctx, content)
    if problems:
        return {"accepted": False, "kind": kind, "key": key, "problems": problems}, 1
    hid = ctx.harness["id"]
    ctx.store.submit(hid, ctx.stage.name, kind, key, content, actor=ctx.actor)
    return {"accepted": True, "kind": kind, "key": key, "record": ctx.store.artifact(hid, kind, key)["id"]}


def submit_args(parser):
    parser.add_argument("kind", help="提交种类")
    parser.add_argument("file", help="本工作目录内的 JSON 文件")


def issue_lines(problems):
    """Group equal row diagnostics for display only. Keep the precise IDs, including gaps."""
    grouped = {}
    for message in problems:
        location, sep, reason = message.partition(": ")
        if message.startswith("缺少 "):
            prefix, location, suffix = "缺少 ", message[3:], ""
        elif sep and location and (" " not in location or location.startswith("第 ")):
            prefix, suffix = "", sep + reason
        else:
            prefix, location, suffix = message, "", ""
        grouped.setdefault((prefix, suffix), {})[location] = None
    return [prefix + "、".join(locations) + suffix for (prefix, suffix), locations in grouped.items()]


def problems_text(problems):
    return "\n".join(f"- {line}" for line in issue_lines(problems))


def signal_lines(signals):
    by_reason = {}
    for s in signals:
        by_reason.setdefault(s["reason"], []).append(s["row"])
    return [f"  提示 {'、'.join(ids)}: {reason}" for reason, ids in by_reason.items()]


def submit_text(data):
    if data["accepted"]:
        return f"已入库 {data['kind']}/{data['key']}"
    return f"未入库 {data['kind']}/{data['key'] or '?'}：\n" + problems_text(data["problems"])


def _extra_jsonl(ctx, name):
    text = ctx.store.source_extra(name)
    return [json.loads(line) for line in (text or "").splitlines() if line.strip()]


def stats(ctx, args):
    c = ctx.store.conn
    rows = _rows_sql(ctx)
    found = sorted(source_blocks(ctx), key=lambda b: -b["row_count"])
    sizes = [(b["id"], b["row_count"]) for b in found]
    graph = json.loads(ctx.store.source_extra("graph.json") or '{"edges": []}')
    counts = c.execute(
        f"SELECT COUNT(*), COALESCE(SUM(r.translatable != 0), 0), COALESCE(SUM(r.speaker_id IS NULL), 0), "
        f"COALESCE(SUM(json_extract(r.data, '$.continuation_of') IS NOT NULL), 0), "
        f"(SELECT COUNT(*) FROM speaker WHERE active), (SELECT COUNT(*) FROM chapter WHERE active) {rows}").fetchone()
    return {"blocks": len(sizes), "rows": counts[0], "translatable_rows": counts[1],
            "block_kinds": dict(Counter(b.get("kind") for b in found)),
            "row_types": dict(c.execute(f"SELECT r.type, COUNT(*) {rows} GROUP BY r.type ORDER BY 2 DESC").fetchall()),
            "speakers": counts[4], "rows_without_speaker": counts[2], "continuations": counts[3], "chapters": counts[5],
            "choices": len(_extra_jsonl(ctx, "choices.jsonl")), "graph_edges": len(graph.get("edges", [])),
            "empty_blocks": [b for b, n in sizes if n == 0], "largest_blocks": sizes[:5], "smallest_blocks": sizes[-5:]}


def stats_text(data):
    lines = [f"剧情块 {data['blocks']}，消息 {data['rows']}（可译 {data['translatable_rows']}），"
             f"说话人 {data['speakers']}，章节 {data['chapters']}，选择肢 {data['choices']}，跳转边 {data['graph_edges']}",
             "块类型：" + "，".join(f"{k} {v}" for k, v in data["block_kinds"].items()),
             "消息类型：" + "，".join(f"{k} {v}" for k, v in data["row_types"].items()),
             f"无说话人 {data['rows_without_speaker']}，追加消息 {data['continuations']}",
             "最大的块：" + "，".join(f"{b}({n})" for b, n in data["largest_blocks"]),
             "最小的块：" + "，".join(f"{b}({n})" for b, n in data["smallest_blocks"])]
    if data["empty_blocks"]:
        lines.append("空块：" + " ".join(data["empty_blocks"]))
    return "\n".join(lines)


def speakers(ctx, args):
    rows = _rows_sql(ctx)
    counts = dict(ctx.store.conn.execute(f"SELECT r.speaker_id, COUNT(*) {rows} GROUP BY r.speaker_id").fetchall())
    first = {}
    for sid, bid in ctx.store.conn.execute(f"SELECT r.speaker_id, r.block {rows} ORDER BY b.ord, r.ord"):
        first.setdefault(sid, bid)
    return {"speakers": [{**s, "rows": counts.get(sid, 0), "first_block": first.get(sid)}
                         for sid, s in sorted(ctx.store.speakers().items())],
            "rows_without_speaker": counts.get(None, 0)}


def speakers_text(data):
    lines = [f"{s['id']} | {s.get('name') or ('（空白名牌）' if s.get('blank') else '（无名字）')} | "
             f"{s.get('status') or '-'} | {s['rows']} 条 | 首见 {s['first_block'] or '-'}" for s in data["speakers"]]
    return "\n".join(lines + [f"无说话人的消息 {data['rows_without_speaker']} 条"])


def chapters(ctx, args):
    return {"chapters": ctx.store.chapters()}


def chapters_text(data):
    return "\n".join(f"{c['id']} | {c.get('title')} | 起始块 {c.get('first_block')} | {c.get('image') or '-'}"
                     for c in data["chapters"]) or "（无章节）"


def block_filter_args(parser):
    parser.add_argument("--block", help="只看与该块相关的条目")


def choices(ctx, args):
    items = _extra_jsonl(ctx, "choices.jsonl")
    if args.block:
        items = [c for c in items if c.get("block") == args.block
                 or any(o.get("target") == args.block for o in c.get("options", []))]
    return {"choices": items}


def choices_text(data):
    lines = []
    for c in data["choices"]:
        lines.append(f"{c['id']} | 块 {c['block']} | 提示 {c.get('prompt') or '-'}")
        lines += [f"    {o.get('row')} → {o.get('target') or '（未写跳转）'} | {o.get('text', '')}" for o in c.get("options", [])]
    return "\n".join(lines) or "（无选择肢）"


def graph(ctx, args):
    edges = json.loads(ctx.store.source_extra("graph.json") or '{"edges": []}').get("edges", [])
    if args.block:
        edges = [e for e in edges if args.block in (e.get("from"), e.get("to"))]
    linked = {b for e in edges for b in (e.get("from"), e.get("to"))}
    # Adapted edition blocks follow their originals' links and are never in the source graph.
    isolated = [] if args.block else [b["id"] for b in ctx.store.blocks(None) if b["id"] not in linked]
    return {"edges": edges, "isolated_blocks": isolated}


def graph_text(data):
    lines = [f"{e['from']} → {e['to']} ({e.get('via')})" for e in data["edges"]]
    if data["isolated_blocks"]:
        lines.append("不在跳转图中的块：" + " ".join(data["isolated_blocks"]))
    return "\n".join(lines) or "（无跳转图）"


def brief(ctx, args):
    from emt.documents import guides
    if args.block and ctx.store.block(args.block) is None:
        raise ToolError(f"没有剧情块 {args.block}")
    return {"block": args.block, "tags": guides.focus(ctx.store, args.block) if args.block else [],
            "briefing": guides.for_context(ctx, args.block)}


def brief_args(parser):
    parser.add_argument("block", nargs="?", help="缺省只列适用于全部块的指导")


def brief_text(data):
    from emt.documents import guides
    return guides.brief_text(data)


COMMANDS = {
    "brief": Command("翻译指导：本阶段对某块（或全部块）适用的指导文档", brief, brief_args, brief_text),
    "blocks": Command("列出剧情块", blocks, text=blocks_text),
    "block": Command("读取一个剧情块的全部原文，含顺序、类型、路线和视野", block, block_args, block_detail_text),
    "search": Command("在原文中查找字面文字（--at 限定视野）", search, search_args, search_text),
    "meta": Command("用户维护的基础资料", meta, text=meta_text),
    "submit": Command("校验并提交本目录内的产物文件", submit, submit_args, submit_text),
    "stats": Command("全作统计：块、消息、类型、说话人、选择肢、跳转", stats, text=stats_text),
    "speakers": Command("说话人表及使用次数", speakers, text=speakers_text),
    "chapters": Command("章节卡", chapters, text=chapters_text),
    "choices": Command("选择肢及跳转目标", choices, block_filter_args, choices_text),
    "graph": Command("块之间的跳转", graph, block_filter_args, graph_text),
}


def pick(*names):
    return {name: COMMANDS[name] for name in names}
