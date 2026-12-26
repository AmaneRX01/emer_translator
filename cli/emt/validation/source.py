"""Load and validate an input source/ directory; the contract is INPUT.md at the repository root.

``Source(dir)`` raises on any error. ``check(dir)`` returns (errors, warnings) without raising,
for ``source check``. The directory is only read; import copies it into the project.
"""
from __future__ import annotations

import json
from pathlib import Path

from emt.errors import ToolError
from emt.validation.common import strings, text_ok

TYPES = {"text", "dialogue", "narration", "inner_voice", "verse", "mixed", "scene_description",
         "choice_prompt", "choice_option", "caption", "system", "other"}
BLOCK_KINDS = {"main", "interlude", "system", "route", "other"}
REQUIRED = ("blocks.jsonl", "speakers.jsonl")
OPTIONAL = ("chapters.jsonl", "choices.jsonl", "images.jsonl", "graph.json")
EXTRAS = ("choices.jsonl", "images.jsonl", "graph.json")
ROW_KEYS = {"id", "type", "speaker_id", "speaker_name", "text", "translatable", "voice", "continuation_of", "segments",
            "derived_from"}
BLOCK_KEYS = {"id", "order", "kind", "title", "chapter", "route", "visible", "entry", "edition", "derived_from"}
SPEAKER_KEYS = {"id", "name", "blank", "status"}
CHAPTER_KEYS = {"id", "title", "first_block", "image"}


def story_visibility_problems(blocks, editions):
    """Check the declared read horizons of the selected story lines."""
    positions = {block["id"]: i for i, block in enumerate(blocks)}
    lines = {block["id"]: block.get("edition") for block in blocks}
    selected = [block for block in blocks if block.get("edition") in editions]
    visible = {block["id"]: set(block.get("visible") or []) for block in selected}
    entries = {block["id"] for block in blocks if block.get("entry")}
    routes = {}
    problems = []
    closed = set()
    for block in selected:
        bid = block["id"]
        if block.get("kind") != "system":
            routes.setdefault((lines[bid], block.get("route")), []).append(block)
            if "visible" not in block:
                problems.append(f"{bid} 缺少 visible 前置视野")
        seen = visible[bid]
        # A checked predecessor already proves closure for all its ancestors. Visit newest
        # first: on a linear path just one subset check per block suffices.
        covered = set()
        start = len(problems)
        for before in sorted(block.get("visible") or [], key=lambda b: positions.get(b, -1), reverse=True):
            if before in covered:
                continue
            if before not in positions or lines[before] != lines[bid] or positions[before] >= positions[bid]:
                problems.append(f"{bid} 的 visible 引用了 {before}，须引用同一故事线中更早的有效块")
            elif not visible[before].issubset(seen):
                missing = "、".join(sorted(visible[before] - seen))
                problems.append(f"{bid} 的 visible 缺少 {before} 的前置块 {missing}")
                break
            elif before in closed:
                if len(visible[before]) + 1 == len(seen):
                    break
                covered.add(before)
                covered.update(visible[before])
                if len(covered) == len(seen):
                    break
        if len(problems) == start:
            closed.add(bid)
    for (edition, route), group in routes.items():
        if len(group) < 2 or any(visible[block["id"]] for block in group):
            continue
        pending = []
        for block in group:
            origins = block.get("derived_from") or []
            if block["id"] not in entries and not (origins and entries.issuperset(origins)):
                pending.append(block["id"])
        if pending:
            label = f"{edition or '原作'} · {route or '未标路线'}"
            sample = "、".join(pending[:5]) + ("…" if len(pending) > 5 else "")
            problems.append(f"{label}有 {len(pending)} 个块的前置视野为空，独立入口待确认（{sample}）")
    return problems


class Report:
    def __init__(self):
        self.errors, self.warnings = [], []

    def error(self, text):
        self.errors.append(text)

    def warn(self, text):
        self.warnings.append(text)


def read_text(path, report=None):
    """The file's text, or None after reporting why it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        (report.error if report else _raise)(f"{path.name}: 不是 UTF-8 编码: {exc}")
    except OSError as exc:
        (report.error if report else _raise)(f"无法读取 {path}: {exc}")
    return None


def parse_jsonl(text, path, report=None):
    items = []
    for number, line in enumerate((text or "").split("\n"), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            if report is None:
                raise ToolError(f"{path}:{number}: JSON 无法解析: {exc}") from exc
            report.error(f"{path.name}:{number}: JSON 无法解析: {exc}")
            continue
        if not isinstance(item, dict):
            (report.error if report else _raise)(f"{path.name}:{number}: 每行必须是 JSON 对象")
            continue
        items.append(item)
    return items


def read_jsonl(path, report=None):
    return parse_jsonl(read_text(path, report), path, report)


def _raise(text):
    raise ToolError(text)


def _unknown(report, where, item, allowed):
    extra = sorted(set(item) - allowed)
    if extra:
        report.warn(f"{where}: 未定义字段 {', '.join(extra)}（保留但工具不使用）")


def _among(value, known):
    """A hand-written list or object where an id belongs is simply not one of the known ids."""
    return isinstance(value, str) and value in known


class Source:
    @classmethod
    def from_data(cls, blocks, chapters, speakers, rows, extras):
        """Validate a composed incremental view with the same admission rules as files."""
        source = cls.__new__(cls)
        source.report = Report()
        source.blocks, source.chapters, source.speakers, source.rows = blocks, chapters, speakers, rows
        source.extras = extras
        try:
            source.choices = parse_jsonl(extras.get("choices.jsonl"), Path("choices.jsonl"))
            source.images = parse_jsonl(extras.get("images.jsonl"), Path("images.jsonl"))
            source.graph = json.loads(extras["graph.json"]) if "graph.json" in extras else None
        except (ValueError, TypeError) as exc:
            raise ToolError(f"附加原文数据不是有效 JSON: {exc}") from exc
        blocks_ = source._blocks()
        source._chapters(blocks_)
        speakers_ = source._speakers()
        rows_ = source._rows(blocks_, speakers_)
        source._choices(blocks_, rows_)
        source._graph(blocks_)
        source._images()
        source._finish(True)
        return source

    @classmethod
    def validate_rows(cls, blocks, rows, speakers, *, locations=None, choices=None, all_blocks=None, strict=True):
        """Validate rows for a subset of blocks (and optionally their choices) using the same admission rules."""
        source = cls.__new__(cls)
        source.report = Report()
        source.rows = rows
        source._rows(blocks, speakers, locations)
        if choices is not None:
            source.choices = choices
            source._choices(all_blocks if all_blocks is not None else blocks, locations)
        source._finish(strict)
        return source.report.errors

    def __init__(self, directory, report=None):
        self.dir = Path(directory).resolve()
        strict = report is None
        self.report = report = report or Report()
        for name in REQUIRED:
            if not (self.dir / name).is_file():
                report.error(f"缺少必需文件 {name}")
        if not (self.dir / "rows").is_dir():
            report.error("缺少必需目录 rows/")
        if report.errors:
            return self._finish(strict)
        load = lambda name: read_jsonl(self.dir / name, report) if (self.dir / name).is_file() else []
        self.blocks = load("blocks.jsonl")
        self.blocks.sort(key=lambda b: b.get("order") if type(b.get("order")) is int else 0)
        self.chapters = load("chapters.jsonl")
        self.speakers = load("speakers.jsonl")
        # Extras are kept verbatim for import and parsed from the same text for validation.
        self.extras = {name: text for name in EXTRAS if (self.dir / name).is_file()
                       and (text := read_text(self.dir / name, report)) is not None}
        self.choices = parse_jsonl(self.extras.get("choices.jsonl"), self.dir / "choices.jsonl", report)
        self.images = parse_jsonl(self.extras.get("images.jsonl"), self.dir / "images.jsonl", report)
        self.graph = None
        if "graph.json" in self.extras:
            try:
                self.graph = json.loads(self.extras["graph.json"])
            except ValueError as exc:
                report.error(f"graph.json 无法解析: {exc}")
        self.rows = {}
        for b in self.blocks:
            bid = b.get("id")
            if isinstance(bid, str) and bid:
                path = self.dir / "rows" / f"{bid}.jsonl"
                if path.is_file():
                    self.rows[bid] = read_jsonl(path, report)
                else:
                    report.error(f"剧情块 {bid} 缺少 rows/{bid}.jsonl")
        self._validate()
        return self._finish(strict)

    def _finish(self, strict):
        if strict and self.report.errors:
            errors = self.report.errors
            raise ToolError("原文校验失败：\n" + "\n".join(errors[:50])
                            + (f"\n……共 {len(errors)} 项" if len(errors) > 50 else ""))

    @property
    def row_count(self):
        return sum(len(rows) for rows in self.rows.values())

    # ---- validation ------------------------------------------------------

    def _validate(self):
        r = self.report
        blocks = self._blocks()
        self._chapters(blocks)
        speakers = self._speakers()
        rows = self._rows(blocks, speakers)
        self._row_origins(blocks, rows)
        self._choices(blocks, rows)
        self._graph(blocks)
        self._images()
        known = {*REQUIRED, *OPTIONAL, "rows"}
        for path in sorted(self.dir.iterdir()):
            if path.name not in known:
                r.warn(f"未定义的文件 {path.name}（不会导入）")
        listed = {f"{b}.jsonl" for b in blocks}
        for path in sorted((self.dir / "rows").iterdir()):
            if path.name not in listed:
                r.warn(f"rows/{path.name} 不对应 blocks.jsonl 中的剧情块（不会导入）")

    def _blocks(self):
        r, ids, orders = self.report, {}, set()
        for i, b in enumerate(self.blocks, 1):
            bid = b.get("id")
            where = f"blocks.jsonl 第 {i} 条"
            if not text_ok(bid):
                r.error(f"{where}: id 必须是非空字符串")
                continue
            where = f"blocks.jsonl {bid}"
            if bid in ids:
                r.error(f"{where}: id 重复")
            ids[bid] = b
            _unknown(r, where, b, BLOCK_KEYS)
            order = b.get("order")
            if type(order) is not int:
                r.error(f"{where}: order 必须是整数")
            elif order in orders:
                r.error(f"{where}: order {order} 重复")
            else:
                orders.add(order)
            if b.get("kind", "main") not in BLOCK_KINDS:
                r.error(f"{where}: kind 只能是 {', '.join(sorted(BLOCK_KINDS))}")
            for key in ("title", "chapter", "route"):
                if b.get(key) is not None and not isinstance(b.get(key), str):
                    r.error(f"{where}: {key} 必须是字符串或 null")
        for bid, b in ids.items():
            visible = b.get("visible", [])
            if not isinstance(visible, list) or not all(isinstance(v, str) for v in visible):
                r.error(f"blocks.jsonl {bid}: visible 必须是剧情块 id 数组")
                continue
            for v in visible:
                if v not in ids:
                    r.error(f"blocks.jsonl {bid}: visible 引用不存在的块 {v}")
                elif v == bid:
                    r.error(f"blocks.jsonl {bid}: visible 不能包含自身")
            entry = b.get("entry", False)
            if type(entry) is not bool:
                r.error(f"blocks.jsonl {bid}: entry 必须是布尔值")
            elif entry and b.get("visible") != []:
                r.error(f"blocks.jsonl {bid}: entry 为 true 时，visible 须明确为 []")
            # An adapted edition block names its edition and the original blocks it was adapted from.
            edition, origins = b.get("edition"), b.get("derived_from")
            if (edition is None) != (origins is None):
                r.error(f"blocks.jsonl {bid}: edition 与 derived_from 须同时出现")
            elif edition is not None:
                if not text_ok(edition):
                    r.error(f"blocks.jsonl {bid}: edition 必须是非空字符串")
                if not origins or not strings(origins):
                    r.error(f"blocks.jsonl {bid}: derived_from 必须是非空的剧情块 id 数组")
                    continue
                # An excluded original leaves its edition block orphaned (adapt prune), not invalid.
                for v in origins:
                    if v in ids and ids[v].get("edition") is not None:
                        r.error(f"blocks.jsonl {bid}: derived_from 必须引用原作剧情块，{v} 是改写块")
        return ids

    def _chapters(self, blocks):
        r, ids = self.report, set()
        for c in self.chapters:
            cid = c.get("id")
            if not text_ok(cid):
                r.error("chapters.jsonl: 章节缺少 id")
                continue
            if cid in ids:
                r.error(f"chapters.jsonl {cid}: id 重复")
            ids.add(cid)
            _unknown(r, f"chapters.jsonl {cid}", c, CHAPTER_KEYS)
            if not isinstance(c.get("title"), str):
                r.error(f"chapters.jsonl {cid}: title 必须是字符串")
            if c.get("first_block") not in blocks:
                r.error(f"chapters.jsonl {cid}: first_block 不是已有剧情块")
        for bid, b in blocks.items():
            if b.get("chapter") is not None and self.chapters and b["chapter"] not in ids:
                r.error(f"blocks.jsonl {bid}: chapter {b['chapter']} 不在 chapters.jsonl")

    def _speakers(self):
        r, ids = self.report, set()
        for s in self.speakers:
            sid = s.get("id")
            if not text_ok(sid):
                r.error("speakers.jsonl: 说话人缺少 id")
                continue
            if sid in ids:
                r.error(f"speakers.jsonl {sid}: id 重复")
            ids.add(sid)
            _unknown(r, f"speakers.jsonl {sid}", s, SPEAKER_KEYS)
            if s.get("name") is not None and not isinstance(s.get("name"), str):
                r.error(f"speakers.jsonl {sid}: name 必须是字符串或 null")
            if "blank" in s and not isinstance(s["blank"], bool):
                r.error(f"speakers.jsonl {sid}: blank 必须是布尔值")
            if s.get("name") is None and not s.get("blank"):
                r.warn(f"speakers.jsonl {sid}: 没有 name 且未标 blank")
        return ids

    def _rows(self, blocks, speakers, located=None):
        """{row id: (block id, index)}; checks each message and its references."""
        r = self.report
        located = {} if located is None else located
        for bid in sorted(self.rows, key=lambda b: blocks[b].get("order", 0) if b in blocks else 0):
            for index, row in enumerate(self.rows[bid]):
                rid = row.get("id")
                if not text_ok(rid):
                    r.error(f"rows/{bid}.jsonl 第 {index + 1} 条: id 必须是非空字符串")
                    continue
                where = f"rows/{bid}.jsonl {rid}"
                if located.get(rid) is not None:
                    r.error(f"{where}: id 与 {located[rid][0]} 中的消息重复")
                located[rid] = (bid, index)
                _unknown(r, where, row, ROW_KEYS)
                if not _among(row.get("type"), TYPES):
                    r.error(f"{where}: type 无效 {row.get('type')!r}")
                text = row.get("text")
                if not isinstance(text, str):
                    r.error(f"{where}: text 必须是字符串")
                    text = ""
                elif not text.strip() and row.get("translatable", True):
                    r.warn(f"{where}: 可译消息的 text 为空")
                if "translatable" in row and not isinstance(row["translatable"], bool):
                    r.error(f"{where}: translatable 必须是布尔值")
                if "speaker_id" not in row:
                    r.error(f"{where}: 缺少 speaker_id（未知请显式写 null）")
                elif row["speaker_id"] is not None and not _among(row["speaker_id"], speakers):
                    r.error(f"{where}: speaker_id {row['speaker_id']} 不在 speakers.jsonl")
                for key in ("speaker_name", "voice"):
                    if row.get(key) is not None and not isinstance(row[key], str):
                        r.error(f"{where}: {key} 必须是字符串或 null")
                self._segments(where, row, text, speakers)
                # A row mapping only names original rows; editing or excluding them never blocks source changes.
                origins = row.get("derived_from")
                if origins is not None and not strings(origins):
                    r.error(f"{where}: derived_from 必须是原文行 id 数组")
                if origins is not None and not blocks.get(bid, {}).get("derived_from"):
                    r.error(f"{where}: 只有改写版本的块中的消息可以写 derived_from")
        for bid, rows in self.rows.items():
            visible = set(blocks.get(bid, {}).get("visible") or [])
            for index, row in enumerate(rows):
                target = row.get("continuation_of")
                if target is None:
                    continue
                where = f"rows/{bid}.jsonl {row.get('id')}"
                home = located.get(target)
                if home is None:
                    r.error(f"{where}: continuation_of 指向不存在的消息 {target}")
                elif home[0] == bid and home[1] >= index:
                    r.error(f"{where}: continuation_of 必须指向本块中更早的消息")
                elif home[0] != bid and home[0] not in visible:
                    r.error(f"{where}: continuation_of 指向的 {target} 不在本块或可见前文")
        return located

    def _row_origins(self, blocks, rows):
        """An input directory maps edition rows only to rows of their block's originals. Incremental views skip
        this: editing, moving or excluding an original row afterwards never blocks source changes."""
        for bid, items in self.rows.items():
            origins = blocks.get(bid, {}).get("derived_from")
            if not isinstance(origins, list):
                continue
            for row in items:
                mapped = row.get("derived_from")
                for v in mapped if isinstance(mapped, list) else []:
                    if isinstance(v, str) and rows.get(v, (None,))[0] not in origins:
                        self.report.error(f"rows/{bid}.jsonl {row.get('id')}: derived_from 中的 {v} 不是本块 derived_from 原作块中的消息")

    def _segments(self, where, row, text, speakers):
        r = self.report
        segments = row.get("segments")
        if row.get("type") == "mixed" and segments is None:
            r.error(f"{where}: mixed 消息必须提供 segments")
        if segments is None:
            return
        if row.get("type") != "mixed":
            r.error(f"{where}: 只有 mixed 消息可以有 segments")
        if not isinstance(segments, list) or len(segments) < 2:
            r.error(f"{where}: segments 至少两段")
            return
        cursor = 0
        for i, seg in enumerate(segments):
            at = f"{where} segments[{i}]"
            if not isinstance(seg, dict) or type(seg.get("start")) is not int or type(seg.get("end")) is not int:
                r.error(f"{at}: 必须有整数 start、end")
                return
            if seg["start"] != cursor or seg["end"] <= seg["start"]:
                r.error(f"{at}: 片段必须按顺序无缺口、无重叠、非空地覆盖正文")
                return
            if not _among(seg.get("type"), TYPES - {"mixed"}):
                r.error(f"{at}: type 无效（不能是 mixed）")
            if seg.get("speaker_id") is not None and not _among(seg["speaker_id"], speakers):
                r.error(f"{at}: speaker_id 不在 speakers.jsonl")
            if seg.get("speaker_name") is not None and not isinstance(seg["speaker_name"], str):
                r.error(f"{at}: speaker_name 必须是字符串或 null")
            cursor = seg["end"]
        if cursor != len(text):
            r.error(f"{where}: segments 覆盖到 {cursor}，正文长度为 {len(text)}（按码点计）")

    def _choices(self, blocks, rows):
        r, ids = self.report, set()
        for c in self.choices:
            cid = c.get("id")
            where = f"choices.jsonl {cid}"
            if not text_ok(cid) or cid in ids:
                r.error(f"{where}: id 缺失或重复")
                continue
            ids.add(cid)
            bid = c.get("block")
            if bid not in blocks:
                r.error(f"{where}: block 不是已有剧情块")
                continue
            prompt = c.get("prompt")
            if prompt is not None and rows.get(prompt, (None,))[0] != bid:
                r.error(f"{where}: prompt {prompt} 不是本块的消息")
            options = c.get("options")
            if not isinstance(options, list) or not options:
                r.error(f"{where}: options 必须是非空数组")
                continue
            for o in options:
                if not isinstance(o, dict) or rows.get(o.get("row"), (None,))[0] != bid:
                    r.error(f"{where}: 选项 {o.get('row') if isinstance(o, dict) else json.dumps(o)} 不是本块的消息")
                elif o.get("target") is not None and o["target"] not in blocks:
                    r.error(f"{where}: 选项 {o['row']} 的 target 不是已有剧情块")

    def _graph(self, blocks):
        if self.graph is None:
            return
        r = self.report
        edges = self.graph.get("edges") if isinstance(self.graph, dict) else None
        if not isinstance(edges, list):
            r.error("graph.json: 必须是 {\"edges\": [...]}")
            return
        for i, e in enumerate(edges):
            if not isinstance(e, dict) or e.get("from") not in blocks or e.get("to") not in blocks:
                r.error(f"graph.json edges[{i}]: from/to 必须是已有剧情块")
            elif not text_ok(e.get("via")):
                r.error(f"graph.json edges[{i}]: via 必须是非空字符串")

    def _images(self):
        for i, item in enumerate(self.images):
            if not text_ok(item.get("image")):
                self.report.error(f"images.jsonl 第 {i + 1} 条: image 必须是非空字符串")


def check(directory):
    """(errors, warnings, summary) without raising."""
    report = Report()
    directory = Path(directory)
    if not directory.is_dir():
        return [f"不是目录: {directory}"], [], {}
    source = Source(directory, report)
    summary = {}
    if not report.errors or hasattr(source, "rows"):
        summary = {"blocks": len(getattr(source, "blocks", [])), "rows": source.row_count if hasattr(source, "rows") else 0,
                   "speakers": len(getattr(source, "speakers", [])), "chapters": len(getattr(source, "chapters", []))}
    return report.errors, report.warnings, summary
