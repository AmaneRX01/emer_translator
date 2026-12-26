"""The coordinator's project-wide guide classification round."""
from copy import deepcopy
from uuid import uuid4

from emt.consistency.inputs import forget
from emt.database.project_lock import locked
from emt.database.source_delta import version
from emt.documents import catalog, guides
from emt.documents.files import write, write_json
from emt.errors import ToolError
from emt.paths import check_name
from emt.serialization import digest, dumps
from emt.stages import common
from emt.validation.common import strings


TEMPLATE = "routing-template.json"


def plan_args(parser):
    parser.add_argument("file", nargs="?", help=f"本目录内的分块方案 JSON；省略时把当前方案写入 {TEMPLATE}")


def apply_args(parser):
    parser.add_argument("file", help="用户在本次对话中审阅的方案文件")
    parser.add_argument("--confirmed", required=True, help="用户明确同意的那次预览编号")


def fingerprint(store):
    """Inputs reviewed in this round, independent of translation or unrelated knowledge writes."""
    registered = {i["key"]: i["data"] for i in store.knowledge_items("blocktags:")}
    return digest(dumps([version(store), guides.manifest(store), guides.guides(store), registered,
                         catalog.speaker_assignments(store), [b["id"] for b in store.blocks()]]))


def status(store):
    if not guides.manifest(store)["guides"]:
        return "empty"
    receipt = store.technical_meta().get("guide_routing", {})
    return "applied" if receipt.get("state") == fingerprint(store) else "pending"


def template(store):
    stored = {i["key"].removeprefix("blocktags:"): i["data"]["tags"] for i in store.knowledge_items("blocktags:")}
    return {"tags": guides.tagdefs(store),
            "blocks": {b["id"]: stored.get(b["id"], None if b.get("edition") else []) for b in store.blocks()},
            "guides": {g["file"]: None if g.get("draft") and g["tags"] == "*" else g["tags"]
                       for g in guides.guides(store)}}


def coverage(values, required, label):
    required = set(required)
    missing = sorted(required - values.keys())
    unknown = sorted(values.keys() - required)
    if missing or unknown:
        raise ToolError(f"{label}必须逐项列全。缺少 {', '.join(missing)}。未知 {', '.join(unknown)}")


def check_tags(values, definitions, label):
    if not strings(values) or set(values) - definitions.keys() or len(values) != len(set(values)):
        raise ToolError(f"{label} 须填写已定义且不重复的标签数组")


def preview(store, proposal):
    if (not isinstance(proposal, dict) or proposal.keys() != {"tags", "blocks", "guides"}
            or not all(isinstance(v, dict) for v in proposal.values())):
        raise ToolError("分块方案须含 tags、blocks、guides 三个对象")
    manifest = deepcopy(guides.manifest(store))
    definitions = {}
    speakers = store.speakers()
    for tag, spec in proposal["tags"].items():
        check_name(tag, "标签")
        guides.tag_spec(spec, tag)
        if set(spec.get("speakers", [])) - speakers.keys():
            raise ToolError(f"{tag} 引用了不存在的说话人")
        definitions[tag] = spec
    manifest["tags"] = definitions

    blocks = store.blocks()
    assignments = proposal["blocks"]
    coverage(assignments, (b["id"] for b in blocks), "剧情块")
    for b in blocks:
        value = assignments[b["id"]]
        if value is not None or not b.get("edition"):
            check_tags(value, definitions, b["id"])

    routes = proposal["guides"]
    active = {g["file"]: g for g in guides.guides(store)}
    coverage(routes, active, "指导")
    entries = []
    known_scopes = set(guides.scopes())
    for entry in manifest["guides"]:
        file = entry["file"]
        if file not in active:
            continue
        if not (active[file]["body"] or "").strip():
            raise ToolError(f"{file} 须先补齐可读的指导正文")
        if set(entry["stages"]) - known_scopes or (
                "reveal_after" in entry and entry["reveal_after"] not in assignments):
            raise ToolError(f"{file} 的阶段或揭示块无效，请先核对指导")
        tags = routes[file]
        if tags == "*":
            entry.pop("tags", None)
        else:
            check_tags(tags, definitions, file)
            entry["tags"] = tags
        entry.pop("draft", None)
        entries.append({**entry, "tags": tags})

    from emt.stages import registry
    import json
    scopes = [(s.name, role) for s in registry().values() for role in (s.roles or [None])]
    stored_tags = {i["key"].removeprefix("blocktags:"): i["data"] for i in store.knowledge_items("blocktags:")}
    override_speakers = catalog.speaker_assignments(store)
    block_speakers = {}
    for r in store.conn.execute("SELECT id,block,speaker_id,data FROM row WHERE active"):
        sp = override_speakers.get(r["id"], r["speaker_id"])
        s = block_speakers.setdefault(r["block"], set())
        if sp:
            s.add(sp)
        raw = r["data"]
        if '"segments"' in raw:
            for seg in json.loads(raw).get("segments") or ():
                if seg_sp := seg.get("speaker_id", sp):
                    s.add(seg_sp)
    block_map = {b["id"]: b for b in blocks}
    reviewed = {}
    for block in blocks:
        bid = block["id"]
        tags = assignments[bid]
        if tags is None:
            inherited = set()
            for origin in block["derived_from"]:
                registered = assignments[origin] if origin in assignments else stored_tags.get(origin, {}).get("tags", [])
                inherited.update(registered)
            tags = sorted(inherited.intersection(definitions))
        excluded = stored_tags.get(bid, {}).get("excluded", []) if assignments[bid] is not None else []
        effective = guides.effective_tags(definitions, sorted(tags), block_speakers.get(bid, set()), excluded)
        if not effective:
            raise ToolError(f"块 {bid} 尚未归类，请指定文体或其他适用标签")
        horizon = set(block.get("visible") or []) | {bid}
        for b in list(horizon):
            horizon.update((block_map.get(b) or {}).get("derived_from") or ())
        visibility = {}
        for stage, role in scopes:
            seen = horizon if guides.horizon_limited(stage, role) else None
            scope = ".".join(filter(None, (stage, role)))
            for g in entries:
                if guides.applies(g, stage, role, effective) and guides.visible(g, seen):
                    group = scope + ("@" + ",".join(g["editions"]) if "editions" in g else "")
                    visibility.setdefault(group, []).append(g["file"])
        reviewed[bid] = {"tags": effective, "guides": visibility}
    token = digest(fingerprint(store), dumps(proposal))
    return manifest, {"token": token, "blocks": reviewed, "tags": definitions, "guides": entries}


def plan(ctx, args):
    with locked(ctx.store.path):
        if args.file is None:
            current = template(ctx.store)
            write_json(ctx.dir / TEMPLATE, current)
            return {"file": TEMPLATE, "template": current}
        return preview(ctx.store, common.read_submission(ctx, args.file))[1]


def plan_text(data):
    if "template" in data:
        t = data["template"]
        return (f"当前方案已写入 {data['file']}：标签 {len(t['tags'])} 个，剧情块 {len(t['blocks'])} 个，"
                f"指导 {len(t['guides'])} 份。复制为方案文件后编辑，再用 tag-plan <文件> 预览。")
    lines = [f"预览编号：{data['token']}", "", "## 标签"]
    for tag, spec in data["tags"].items():
        speakers = f" | 说话人 {' '.join(spec['speakers'])}" if spec.get("speakers") else ""
        lines.append(f"{tag} | {spec.get('label') or '-'} | {spec.get('kind', 'content')}{speakers}")
    lines += ["", "## 指导"]
    for g in data["guides"]:
        tags = "全部块" if g["tags"] == "*" else "标签 " + " ".join(g["tags"])
        reveal = f" | {g['reveal_after']} 之后" if g.get("reveal_after") else ""
        version = " | 仅版本 " + " ".join(g["editions"]) if g.get("editions") else ""
        lines.append(f"{g['file']} | {g.get('title') or '-'} | 阶段 {' '.join(g['stages'])} | {tags}{reveal}{version}")
    lines += ["", "## 逐块"]
    for bid, b in data["blocks"].items():
        seen = "；".join(f"{scope}: {' '.join(files)}" for scope, files in b["guides"].items()) or "（无指导）"
        lines.append(f"{bid} | 标签 {' '.join(b['tags'])} | {seen}")
    return "\n".join(lines)


def apply(ctx, args):
    store = ctx.store
    proposal = common.read_submission(ctx, args.file)
    with locked(store.path):
        guides.publish_pending(store)
        forget(store)
        receipt = store.technical_meta().get("guide_routing", {})
        if (receipt.get("token") == args.confirmed and receipt.get("proposal") == digest(dumps(proposal))
                and receipt.get("state") == fingerprint(store)):
            return {"applied": True, "token": args.confirmed}
        manifest, reviewed = preview(store, proposal)
        if reviewed["token"] != args.confirmed:
            raise ToolError("方案或项目资料已变化，请重新运行 tag-plan 并在本对话取得用户确认")

        name = uuid4().hex
        staged = store.path.parent / f".guides-{name}.yaml"
        write(staged, guides.dump(manifest))
        try:
            with store.tx(ctx.actor, "guide.classify", args.confirmed) as conn:
                existing_tags = {i["key"].removeprefix("blocktags:"): i for i in store.knowledge_items("blocktags:")}
                editions = {b["id"] for b in store.blocks() if b.get("edition")}
                for bid, tags in proposal["blocks"].items():
                    key = f"blocktags:{bid}"
                    old = existing_tags.get(bid)
                    if tags is None:
                        if old:
                            store.put_knowledge(key, None, deleted=True, actor=ctx.actor)
                    elif (old and set(tags) != set(old["data"]["tags"])) or (
                            not old and (tags or bid in editions)):
                        guides.set_block_tags(store, bid, tags, ctx.actor)
                receipt = {"manifest": name, "token": args.confirmed, "proposal": digest(dumps(proposal))}
                conn.execute("INSERT OR REPLACE INTO meta VALUES ('guide_routing', ?)", (dumps(receipt),))
                forget(store)
                receipt["state"] = fingerprint(store)
                conn.execute("UPDATE meta SET value=? WHERE key='guide_routing'", (dumps(receipt),))
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
        guides.publish_pending(store)
        return {"applied": True, "token": args.confirmed}


def apply_text(data):
    return f"已应用分块方案 {data['token']}"
