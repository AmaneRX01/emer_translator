"""Translation guidance: Markdown bodies the user edits, and the manifest that routes them to harnesses.

    projects/<project>/guides/<file>.md   bodies; the user edits these files directly
    projects/<project>/guides.yaml        tag definitions, and which body reaches which stage and tags

The manifest is written through the tool (``python cli/emt.py guide``, ``tags define``, stage 4
``put guide:<file>``); the user reads it to see the routing::

    tags:
      verse: {label: 诗行, kind: content}
      emma: {label: 埃玛, kind: character, speakers: ['005']}
    guides:
    - file: translation/verse      # guides/translation/verse.md
      stages: [translate, review.structure]
      tags: [verse]                # omitted: every block
      reveal_after: s0012          # omitted: always visible

``stages`` name a stage, or ``<stage>.<role>`` for one role of a multi-role stage. Guides apply in
manifest order; a guide's title is ``title``, else its body's first ``# `` heading, else the file name.
A tag only classifies blocks (``blocktags:<block>`` in the database is ``{tags, rows?, by, note}``); a
character tag also attaches itself to every block where one of its ``speakers`` talks.

Guides are the user's responsibility: neither file enters translation signatures.
"""
from __future__ import annotations

import re

from emt.consistency.inputs import memo
from emt.documents.files import root, write
from emt.errors import ToolError
from emt.validation.common import strings

MANIFEST = "guides.yaml"
FOLDER = "guides"
HEADER = ("# 由工具维护：标签定义与翻译指导的适配（python cli/emt.py guide、tags define，第 4 阶段 put guide:<文件>）。\n"
          "# 指导正文在 guides/ 下，直接编辑对应的 .md 文件。\n")
TAG_KINDS = ("content", "register", "character")
TAG_FIELDS = {"label", "kind", "route", "speakers", "note", "binding_policy"}
GUIDE_FIELDS = {"file", "title", "stages", "tags", "reveal_after", "draft", "editions"}
FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*")
EARLY_STAGES = ("inspection", "reading", "rules", "unification")


# ---- manifest -----------------------------------------------------------------------

def manifest_path(store):
    return root(store) / MANIFEST


def pending_manifest(store):
    """A confirmed file awaiting its rename after the block-tag transaction committed."""
    receipt = store.technical_meta().get("guide_routing", {})
    name = receipt.get("manifest")
    if isinstance(name, str) and re.fullmatch(r"[0-9a-f]{32}", name):
        path = store.path.parent / f".guides-{name}.yaml"
        if path.exists():
            return path
    return None


def publish_pending(store):
    path = pending_manifest(store)
    if path:
        try:
            path.replace(manifest_path(store))
        except OSError as exc:
            raise ToolError("分块方案已登记，暂时无法更新 guides.yaml。请关闭占用文件的编辑器后重试") from exc


def manifest_bytes(store):
    path = pending_manifest(store)
    if path:
        try:
            return path.read_bytes()
        except FileNotFoundError:
            pass  # The writer just renamed it into place.
    return manifest_path(store).read_bytes()


def check_file(file):
    if not isinstance(file, str) or not FILE.fullmatch(file) or len(file) > 200:
        raise ToolError(f"指导文档名是 guides/ 下去掉 .md 的相对路径，各段只含字母、数字、点、横线和下划线: {file!r}")
    return file


def body_path(store, file):
    return root(store) / FOLDER / f"{check_file(file)}.md"


def manifest(store):
    """{"tags": {tag: spec}, "guides": [entry]} as stored."""
    def load():
        try:
            data = manifest_bytes(store)
        except FileNotFoundError:
            return {"tags": {}, "guides": []}
        return _load(manifest_path(store), data)
    return memo(store, "guides_manifest", load)


def _load(path, content=None):
    import yaml
    if content is None and not path.is_file():
        return {"tags": {}, "guides": []}
    try:
        data = yaml.safe_load(content.decode("utf-8-sig") if content is not None else path.read_text(encoding="utf-8-sig")) or {}
    except yaml.YAMLError as exc:
        raise ToolError(f"{path} 无法解析: {exc}") from exc
    if not isinstance(data, dict) or set(data) - {"tags", "guides"}:
        raise ToolError(f"{path} 只能有 tags 与 guides 两节")
    tags, guides = data.get("tags") or {}, data.get("guides") or []
    if not isinstance(tags, dict) or not isinstance(guides, list):
        raise ToolError(f"{path}: tags 是映射，guides 是列表")
    for tag, spec in tags.items():
        tag_spec(spec, f"{path.name} 标签 {tag}")
    files = [guide_spec(entry, path.name)["file"] for entry in guides]
    repeated = sorted({f for f in files if files.count(f) > 1})
    if repeated:
        raise ToolError(f"{path.name}: 指导文档重复登记: {' '.join(repeated)}")
    return {"tags": tags, "guides": guides}


def dump(data):
    """The manifest text: no anchors or aliases, short lists inline, so a person can read it."""
    import yaml
    class Dumper(yaml.SafeDumper):
        def ignore_aliases(self, data):
            return True
    return HEADER + yaml.dump(data, Dumper=Dumper, allow_unicode=True, sort_keys=False, width=1000, default_flow_style=None)


def _update(store, change):
    """Apply ``change`` to the manifest as stored now, under the project lock, and write it back."""
    from emt.database.project_lock import locked
    with locked(store.path):
        publish_pending(store)
        data = _load(manifest_path(store))
        result = change(data)
        write(manifest_path(store), dump(data))
        return result


# ---- tags ---------------------------------------------------------------------------

def tag_spec(spec, where="标签定义"):
    if not isinstance(spec, dict) or set(spec) - TAG_FIELDS:
        raise ToolError(f"{where}只能有 {', '.join(sorted(TAG_FIELDS))}")
    if spec.get("kind", "content") not in TAG_KINDS:
        raise ToolError(f"{where}: kind 只能是 content、register、character")
    if spec.get("binding_policy", "enforce") not in ("enforce", "ignore"):
        raise ToolError(f"{where}: binding_policy 只能是 enforce、ignore")
    for field in ("label", "note"):
        if spec.get(field) is not None and not isinstance(spec[field], str):
            raise ToolError(f"{where}: {field} 必须是字符串")
    if "route" in spec and not isinstance(spec["route"], bool):
        raise ToolError(f"{where}: route 必须是 true 或 false")
    if not strings(spec.get("speakers", [])):
        raise ToolError(f"{where}: speakers 必须是说话人 id 字符串数组")
    return spec


def tagdefs(store):
    return manifest(store)["tags"]


def put_tag(store, tag, spec):
    """Define or replace a tag; ``spec`` None removes it, refused while a guide routes by it."""
    from emt.paths import check_name
    check_name(tag, "标签")
    def change(data):
        if spec is not None:
            data["tags"][tag] = tag_spec(spec)
            return True
        if tag not in data["tags"]:
            raise ToolError(f"没有标签 {tag}")
        users = [g["file"] for g in data["guides"] if tag in (g.get("tags") or [])]
        if users:
            raise ToolError(f"标签 {tag} 仍被指导文档使用：{' '.join(users)}")
        del data["tags"][tag]
        return False
    return {"tag": tag, "defined": _update(store, change)}


def tag_entry(store, block):
    """The block's registered tags; an edition block without its own takes its original blocks' tags."""
    item = store.knowledge_item(f"blocktags:{block}")
    if item:
        return item["data"]
    from emt.consistency.inputs import block_data
    info = block_data(store, block) or {}
    if not info.get("edition"):
        return {}
    return {"tags": sorted({t for b in info.get("derived_from") or [] for t in tag_entry(store, b).get("tags", [])})}


def set_block_tags(store, block, tags, actor, note="", *, excluded=None):
    key = f"blocktags:{block}"
    old = (store.knowledge_item(key) or {}).get("data", {})
    tags = sorted(set(tags))
    rows = {t: r for t, r in (old.get("rows") or {}).items() if t in tags}
    data = {"tags": tags, "by": actor, "note": note or old.get("note", ""), **({"rows": rows} if rows else {})}
    excluded = sorted(set(old.get("excluded", []) if excluded is None else excluded) - set(tags))
    if excluded:
        data["excluded"] = excluded
    return store.put_knowledge(key, None, data, actor=actor)


def edit_block_tags(store, block, add, remove):
    """Change the selected memberships, including an exception to a speaker match in this block."""
    from emt.database.project_lock import locked
    with locked(store.path):
        if store.block(block) is None:
            raise ToolError(f"没有剧情块 {block}")
        definitions = tagdefs(store)
        unknown = (add | remove) - definitions.keys()
        if unknown:
            raise ToolError(f"未定义的标签: {' '.join(sorted(unknown))}")
        entry = tag_entry(store, block)
        effective = set(block_tags(store, block))
        add, remove = add - effective, remove & effective
        if add or remove:
            automatic = set(effective_tags(definitions, [], talking(store, block)))
            registered = (set(entry.get("tags", [])) | (add - automatic)) - remove
            excluded = (set(entry.get("excluded", [])) | (remove & automatic)) - add
            set_block_tags(store, block, registered, "user", excluded=excluded)
        return {"block": block, "tags": block_tags(store, block)}


def edit_tag_guides(store, tag, add, remove):
    """Change only this tag's links; an empty list keeps a guide available for later assignment."""
    def change(manifest):
        if tag not in manifest["tags"]:
            raise ToolError(f"未定义的标签: {tag}")
        entries = {entry["file"]: entry for entry in manifest["guides"]}
        unknown = (add | remove) - (entries.keys() - returned(store))
        if unknown:
            raise ToolError(f"指导不存在或已退回: {' '.join(sorted(unknown))}")
        for file in add | remove:
            entry = entries[file]
            current = entry.get("tags", "*")
            if file in add:
                if current == "*":
                    entry["tags"] = [tag]
                elif tag not in current:
                    entry["tags"] = [*current, tag]
            elif current != "*" and tag in current:
                entry["tags"] = [other for other in current if other != tag]
        return {"tag": tag, "added": sorted(add), "removed": sorted(remove)}
    return _update(store, change)


def talking(store, block):
    """Speaker ids talking in a block, including the user's single-row speaker overrides."""
    from emt.documents.catalog import speaker_assignments
    assignments = speaker_assignments(store)
    found = set()
    for row in store.rows(block):
        speaker = assignments.get(row["id"], row.get("speaker_id"))
        found.add(speaker)
        found.update(segment.get("speaker_id", speaker) for segment in row.get("segments") or [])
    return found - {None}


def block_tags(store, block):
    """Stored tags that are defined, then character tags of the speakers in the block."""
    def build():
        defs = tagdefs(store)
        entry = tag_entry(store, block)
        stored = [t for t in entry.get("tags", []) if t in defs]
        return effective_tags(defs, stored, talking(store, block), entry.get("excluded", []))
    return memo(store, ("block_tags", block), build)


def effective_tags(definitions, stored, speakers, excluded=()):
    return stored + [t for t, d in definitions.items()
                     if d.get("kind") == "character" and speakers.intersection(d.get("speakers", []))
                     and t not in stored and t not in excluded]


def binding_ignored(store, block):
    return memo(store, ("binding_ignored", block), lambda: any(
        tagdefs(store)[t].get("binding_policy") == "ignore" for t in block_tags(store, block)))


def focus(store, block):
    """The block's tags with labels and the rows a tagger pointed at."""
    defs = tagdefs(store)
    rows = tag_entry(store, block).get("rows") or {}
    return [{"tag": t, "label": defs[t].get("label") or t, "kind": defs[t].get("kind", "content"),
             **({"rows": rows[t]} if rows.get(t) else {})} for t in block_tags(store, block)]


# ---- guides -------------------------------------------------------------------------

def guide_spec(entry, where="指导"):
    if not isinstance(entry, dict) or set(entry) - GUIDE_FIELDS or "file" not in entry:
        raise ToolError(f"{where}: 每条指导只能有 {', '.join(sorted(GUIDE_FIELDS))}，且必须有 file")
    file = check_file(entry["file"])
    if "draft" in entry and not isinstance(entry["draft"], bool):
        raise ToolError(f"{where} {file}: draft 必须是布尔值")
    stages = entry.get("stages")
    if not isinstance(stages, list) or not stages or not all(isinstance(s, str) and s for s in stages):
        raise ToolError(f"{where} {file}: stages 必须是非空的阶段列表")
    if "editions" in entry:
        from emt.paths import check_name
        editions = entry["editions"]
        if not editions or not strings(editions) or len(set(editions)) != len(editions):
            raise ToolError(f"{where} {file}: editions 必须是不重复的非空版本列表")
        if any(s.partition(".")[0] != "adapt" for s in stages):
            raise ToolError(f"{where} {file}: 限定版本的指导只能用于 adapt 阶段及其角色")
        for eid in editions:
            check_name(eid, "改写版本")
    tags = entry.get("tags", "*")
    if tags != "*" and (not strings(tags) or not all(tags)):
        raise ToolError(f"{where} {file}: tags 应为标签数组，空数组表示暂停下发")
    for field in ("title", "reveal_after"):
        if field in entry and not (isinstance(entry[field], str) and entry[field].strip()):
            raise ToolError(f"{where} {file}: {field} 必须是非空字符串")
    return entry


def returned(store):
    """Guides stage 4 handed back for rework: withheld until rewritten."""
    return {r[0] for r in store.conn.execute("SELECT key FROM work_item WHERE owner='' AND kind='guide'")}


def read_body(path):
    """(text, problem): text is None when the file is missing or unreadable, and problem then says why it is
    unreadable. The user edits these files by hand; one bad file must not take down every reader of the rest."""
    if not path.is_file():
        return None, None
    try:
        return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n"), None
    except UnicodeDecodeError as exc:
        return None, f"不是 UTF-8 文本（第 {exc.start} 字节起无法解码），请改存为 UTF-8 或删除"
    except OSError as exc:
        return None, f"无法读取：{exc.strerror or exc}"


def _scan(store):
    """(files, bodies): the body files under guides/ (sorted names without .md) and {file: (text, problem)}
    (see ``read_body``) for them and every listed guide. Each file is read once per operation."""
    def build():
        folder = root(store) / FOLDER
        paths = sorted(folder.rglob("*.md")) if folder.is_dir() else []
        bodies = {p.relative_to(folder).with_suffix("").as_posix(): read_body(p) for p in paths}
        files = list(bodies)
        for entry in manifest(store)["guides"]:
            if entry["file"] not in bodies:
                bodies[entry["file"]] = read_body(body_path(store, entry["file"]))
        return files, bodies
    return memo(store, "guides_scan", build)


def body_of(store, file, bodies=None):
    """(text, problem) of a guide's body file, as ``read_body`` gives it, from the operation's scan."""
    bodies = _scan(store)[1] if bodies is None else bodies
    return bodies.get(file) or read_body(body_path(store, file))


def guides(store):
    """[{file, title, titled, stages, tags, reveal_after?, body, unreadable?}] in manifest order, without guides
    handed back. ``titled`` says the title is set in the manifest rather than taken from the body; ``body`` is
    None when the file is missing or unreadable (``unreadable`` then says why)."""
    def build():
        hidden = returned(store)
        bodies = _scan(store)[1]
        out = []
        for entry in manifest(store)["guides"]:
            if entry["file"] in hidden:
                continue
            body, problem = body_of(store, entry["file"], bodies)
            heading = next((line[2:].strip() for line in (body or "").splitlines() if line.startswith("# ")), None)
            out.append({**entry, "tags": entry.get("tags", "*"), "titled": "title" in entry,
                        "title": entry.get("title") or heading or entry["file"].rsplit("/", 1)[-1], "body": body,
                        **({"unreadable": problem} if problem else {})})
        return out
    return memo(store, "guides", build)


def unlisted(store):
    """Body files no manifest entry routes (only names a guide can take; see ``invalid``)."""
    listed = {g["file"] for g in manifest(store)["guides"]}
    return [f for f in _scan(store)[0] if f not in listed and FILE.fullmatch(f)]


def invalid(store):
    """Body files whose names cannot be a guide (e.g. spaces or non-ASCII): rename them to route them."""
    return [f for f in _scan(store)[0] if not FILE.fullmatch(f)]


def unreadable(store):
    """{file: problem} for body files, listed or not, that cannot be read as UTF-8 text."""
    files, bodies = _scan(store)
    return {f: bodies[f][1] for f in files if bodies[f][1]}


def problems(store):
    """Manifest entries that cannot apply as written (the file is maintained by the tool, but can be edited),
    and body files that cannot be read."""
    found = [f"guides/{file}.md: {problem}" for file, problem in unreadable(store).items()]
    from emt.consistency.inputs import block_data
    known, tags = set(scopes()), set(tagdefs(store))
    bodies = _scan(store)[1]
    for g in manifest(store)["guides"]:
        found += [f"{g['file']}: 没有阶段/角色 {s}" for s in g["stages"] if s not in known]
        found += [f"{g['file']}: 未定义的标签 {t}" for t in (g.get("tags") or []) if g.get("tags") != "*" and t not in tags]
        if g.get("reveal_after") and block_data(store, g["reveal_after"]) is None:
            found.append(f"{g['file']}: reveal_after 不是剧情块 {g['reveal_after']}")
        if body_of(store, g["file"], bodies) == (None, None):  # neither text nor a reading problem: no file
            found.append(f"{g['file']}: 缺少正文 guides/{g['file']}.md")
    return found


def settle(store, file, actor):
    """A guide stage 4 handed back is settled once it is written or removed again."""
    if file not in returned(store):
        return
    from emt.database import worklist
    with store.tx(actor, "guide.put", file):
        worklist.finish(store, "", "guide", file)


def put_guide(store, file, routing=None, body=None, *, coordinator=False):
    """Write a guide's body and/or its manifest entry. ``routing`` ({stages, tags?, reveal_after?, title?})
    replaces the entry; without it the entry must already exist."""
    check_file(file)
    def change(data):
        entries = data["guides"]
        index = next((i for i, g in enumerate(entries) if g["file"] == file), None)
        if routing is not None:
            entry = guide_spec({"file": file, **{k: v for k, v in routing.items() if v is not None}})
            unknown = [s for s in entry["stages"] if s not in scopes()]
            if unknown:
                raise ToolError(f"没有阶段/角色 {' '.join(unknown)}；可选：{' '.join(scopes())}")
            if "reveal_after" in entry and store.block(entry["reveal_after"]) is None:
                raise ToolError(f"reveal_after 不是剧情块: {entry['reveal_after']}")
            if entry.get("tags", "*") == "*":
                entry.pop("tags", None)
            else:
                undefined = [t for t in entry["tags"] if t not in data["tags"]]
                if undefined:
                    raise ToolError(f"未定义的标签: {' '.join(undefined)}（先用 tags define 定义）")
            if index is None:
                if coordinator:
                    entry["draft"] = True
                entries.append(entry)
            else:
                previous = entries[index]
                if previous.get("draft"):
                    entry["draft"] = True
                elif coordinator and entry.get("tags") != previous.get("tags"):
                    raise ToolError("修改已发布指导的块标签范围须经 tag-plan 预览并在对话中确认")
                entries[index] = entry
        elif index is None:
            raise ToolError(f"{file} 还没有适配：请写明 stages（可选 tags、reveal_after）")
        if body is not None:
            write(body_path(store, file), body.rstrip() + "\n")
    _update(store, change)
    return str(body_path(store, file))


def remove_guide(store, file):
    """Remove a guide's manifest entry and its body."""
    path = body_path(store, file)
    def change(data):
        kept = [g for g in data["guides"] if g["file"] != file]
        if len(kept) == len(data["guides"]) and not path.is_file():
            raise ToolError(f"没有指导文档 {file}")
        data["guides"] = kept
        path.unlink(missing_ok=True)
    _update(store, change)
    return str(path)


# ---- routing ------------------------------------------------------------------------

def scopes():
    """Every valid scope: stage names and ``<stage>.<role>``."""
    from emt import stages
    found = []
    for name, stage in stages.registry().items():
        found.append(name)
        found += [f"{name}.{r}" for r in stage.roles]
    return found


def horizon_limited(stage, role=None):
    """Whether the stage (role) reads only what is visible along the current story path: the early stages
    as they read in order, adapt, translate, compose, and the review reader who reads as a first-time reader."""
    return stage in (*EARLY_STAGES, "adapt", "translate", "compose") or (stage, role) == ("review", "reader")


def matches_scope(scope, stage, role):
    """``scope`` is a stage name (all its roles) or ``<stage>.<role>``."""
    name, _, specific = scope.partition(".")
    return name == stage and (not specific or specific == role)


def applies(guide, stage, role, tags):
    if not any(matches_scope(s, stage, role) for s in guide["stages"]):
        return False
    return guide["tags"] == "*" or bool(set(guide["tags"]) & set(tags))


def visible(guide, seen):
    """``seen`` is the reader's horizon (None: the whole work), with the original blocks behind edition blocks."""
    return seen is None or "reveal_after" not in guide or guide["reveal_after"] in seen


def knowing(store, seen):
    """A horizon plus the original blocks its edition blocks were adapted from (``reveal_after`` names originals)."""
    from emt.consistency.inputs import with_origins
    return None if seen is None else with_origins(store, seen)


def visible_guides(store, seen, wanted=None, *, include_origins=True):
    """Guides within the horizon ``seen`` (None: the whole work; edition blocks bring their originals, see
    ``knowing``) that ``wanted`` accepts. Raises when one cannot be read: never hand a harness guidance
    silently missing a guide meant for it."""
    if include_origins:
        seen = knowing(store, seen)
    found = [g for g in guides(store) if not g.get("draft") and visible(g, seen) and (wanted is None or wanted(g))]
    bad = [f"guides/{g['file']}.md {g['unreadable']}" for g in found if g.get("unreadable")]
    if bad:
        raise ToolError("翻译指导正文无法读取：" + "；".join(bad))
    return found


def brief(store, stage, role, block, seen=None, row_tags=None, *, include_origins=True, edition=None):
    """The guides a ``stage``/``role`` harness gets for ``block`` (None: work-wide guides only)."""
    tags = row_tags if row_tags is not None else block_tags(store, block) if block else []
    def wanted(g):
        return (("editions" not in g or edition in g["editions"]) and
                (block is not None or g["tags"] == "*") and applies(g, stage, role, tags))
    found = visible_guides(store, seen, wanted, include_origins=include_origins)
    return [{"guide": g["file"], "title": g["title"],
             "via": "*" if g["tags"] == "*" else sorted(set(g["tags"]) & set(tags)), "body": g["body"]}
            for g in found if (g["body"] or "").strip()]


def for_context(ctx, block, whole=False, *, edition=None):
    """Current guides within the stage and story horizon."""
    from emt.stages import common
    seen = set(common.horizon(ctx, block)) if block and horizon_limited(ctx.stage.name, ctx.stage.role) and not whole else None
    return brief(ctx.store, ctx.stage.name, ctx.stage.role, block, seen, edition=edition)


def preview(store, scope, block=None, edition=None):
    """What a harness of ``scope`` (``<stage>`` or ``<stage>.<role>``) receives for ``block``."""
    stage, _, role = scope.partition(".")
    if edition and stage != "adapt":
        raise ToolError("只有 adapt 指导预览可指定改写版本")
    if scope not in scopes():
        raise ToolError(f"没有阶段/角色 {scope}；可选：{' '.join(scopes())}")
    seen = None
    if block:
        info = store.block(block)
        if info is None:
            raise ToolError(f"没有剧情块 {block}")
        if horizon_limited(stage, role or None):
            seen = set(info.get("visible") or []) | {block}
    return {"scope": scope, "block": block, "tags": focus(store, block) if block else [],
            "briefing": brief(store, stage, role or None, block, seen, edition=edition)}


def brief_text(data):
    out = []
    if data.get("tags"):
        out.append("标签：" + "、".join(f"{t['label']}({t['tag']})" for t in data["tags"]))
    for item in data["briefing"]:
        via = "全部块" if item["via"] == "*" else "标签 " + "、".join(item["via"])
        out.append(f"## {item['title']}  [{item['guide']}；{via}]\n\n{item['body'].rstrip()}")
    return "\n\n".join(out) or "（本块没有适用的翻译指导）"


def matrix(store):
    """{scope: {tag or "*": [guide files]}} over every guide."""
    found = {}
    for g in guides(store):
        if g.get("draft"):
            continue
        for scope in g["stages"]:
            for tag in (["*"] if g["tags"] == "*" else g["tags"]):
                found.setdefault(scope, {}).setdefault(tag, []).append(g["file"])
    return found
