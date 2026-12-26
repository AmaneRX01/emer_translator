"""Discover and compare the two saved synopses for each block in the review plan."""
from emt.consistency.inputs import value_signature
from emt.database import records, translations
from emt.database.project_lock import locked
from emt.documents import files, guides
from emt.errors import ToolError
from emt.knowledge.view import live
from emt.stages import Command, Role, common
from emt.stages.purify import COLORS, file_args, purify_of
from emt.validation.common import strings


def destination(ctx):
    targets = [{"harness": h["id"], "directory": h["path"]} for h in ctx.store.harnesses()
               if h["stage"] == "review" and h["data"].get("role") == "synopsis" and h["status"] == "active"]
    handoff = {"role": "synopsis", "targets": targets, "command": "python ./synopsis-diff.py packet"}
    if not targets:
        handoff["create_command"] = f"python cli/emt.py harness create {ctx.project} review --role synopsis"
    return handoff


class Comparisons:
    """The inputs and current marks of one comparison harness, in review-plan order."""

    def __init__(self, ctx, block=None):
        plan = purify_of(ctx)
        if block is not None and block not in plan.blocks:
            raise ToolError(f"{block} 不在本阶段范围内")
        self.blocks = plan.blocks if block is None else [block]
        self.projects = live(ctx.store, "synopsis")
        self.readings = {bid: {} for bid in self.blocks}
        language = translations.language_of(ctx.store)
        for h in ctx.store.harnesses():
            if h["status"] != "active" or h["stage"] != ctx.stage.name or h["data"].get("role") != "reader":
                continue
            for bid, row in ctx.store.current_block_texts(f"reader:{h['id']}", language, self.blocks).items():
                self.readings[bid][h["id"]] = row
        self.marks = {m["anchor"].removeprefix("block:"): m for m in records.current_marks(
            ctx.store, "synopsis", harness=ctx.harness["id"]) if m["anchor"].startswith("block:")}

    def project_summary(self, bid):
        return self.projects.get(bid, {}).get("data", {}).get("summary")

    def signature(self, bid):
        return value_signature([bid, self.project_summary(bid), {h: r["body"] for h, r in self.readings[bid].items()}])

    def compared(self, bid):
        mark = self.marks.get(bid)
        return bool(mark) and mark["refs"].get("comparison") == self.signature(bid)

    def status(self):
        ready, compared, waiting = [], [], {}
        for bid in self.blocks:
            missing = []
            if not self.readings[bid]:
                missing.append("reader")
            if not self.project_summary(bid):
                missing.append("project")
            if missing:
                waiting[bid] = missing
            elif self.compared(bid):
                compared.append(bid)
            else:
                ready.append(bid)
        return {"next": ready[0] if ready else None, "ready": ready, "waiting": waiting,
                "compared": compared, "complete": bool(self.blocks) and not ready and not waiting}

    def require_inputs(self, bid):
        if not self.readings[bid]:
            raise ToolError(f"{bid} 还没有阅读者梗概")
        if not self.project_summary(bid):
            raise ToolError(f"{bid} 还没有项目梗概")


def status(ctx, args):
    return Comparisons(ctx).status()


def status_text(data):
    out = [f"下一块：{data['next'] or '（无）'}"]
    if data["ready"]:
        out.append(f"可比对：{' '.join(data['ready'])}")
    names = {"reader": "阅读者梗概", "project": "项目梗概"}
    out += [f"等待 {bid}：缺{'、'.join(names[m] for m in missing)}" for bid, missing in data["waiting"].items()]
    if data["compared"]:
        out.append(f"已比对：{' '.join(data['compared'])}")
    if data["complete"]:
        out.append("全部块都已比对。")
    elif data["next"] is None:
        out.append("没有可比对的块，向调度端报告缺项。")
    return "\n".join(out)


def receipt_dir(ctx):
    return ctx.store.path.parent / "synopsis-dispatch" / ctx.harness["id"]


def packet(ctx, args):
    with locked(ctx.store.path):
        work = Comparisons(ctx, args.block)
        bid = args.block
        if bid is None:
            queue = work.status()
            bid = queue["next"]
            if bid is None:
                return queue
        work.require_inputs(bid)
        # The reply file is a plain serial number; check both receipts and reply dir so it never collides.
        receipts = receipt_dir(ctx)
        replies = ctx.dir / "synopsis"
        issued = [int(p.stem) for d in (receipts, replies) if d.is_dir()
                  for p in d.glob("*.json") if p.stem.isdigit()]
        name = f"{max(issued, default=0) + 1:04d}.json"
        files.write_json(receipts / name, {"block": bid, "comparison": work.signature(bid)})
    (ctx.dir / "synopsis").mkdir(exist_ok=True)
    readings = list(work.readings[bid].values())
    return {"block": bid, "project_synopsis": work.project_summary(bid),
            "reader_synopses": [t["body"] for t in readings],
            "briefing": guides.for_context(ctx, bid), "reply_file": f"synopsis/{name}"}


def packet_text(data):
    if "reply_file" not in data:
        return status_text(data)
    out = [f"# 梗概比对 {data['block']}"]
    if data["briefing"]:
        out.append("# 翻译指导\n\n" + guides.brief_text(data))
    out.append(f"## 项目梗概\n\n{data['project_synopsis']}")
    many = len(data["reader_synopses"]) > 1
    out += [f"## 阅读者梗概{f' {i}' if many else ''}\n\n{text}" for i, text in enumerate(data["reader_synopses"], 1)]
    out.append(f"交稿文件：{data['reply_file']}\n"
               f'交稿格式：{{"block":"{data["block"]}","color":"green|yellow|red","reason":"…","diffs":["…"]}}（diffs 可省略）\n'
               f"交稿命令：python ./synopsis-diff.py submit {data['reply_file']}")
    return "\n\n".join(out)


def packet_args(parser):
    parser.add_argument("block", nargs="?", help="缺省领取第一块已就绪且待比对的梗概")


def submit(ctx, args):
    path = common.submission_path(ctx, args.file)
    receipt = receipt_dir(ctx) / path.name
    if path.parent != ctx.dir / "synopsis" or not receipt.is_file():
        raise ToolError("没有找到这次领取记录，请把结果写入 packet 给出的交稿文件")
    data = common.read_submission(ctx, args.file)
    if (not isinstance(data, dict) or not {"block", "color", "reason"} <= data.keys()
            or data.keys() - {"block", "color", "reason", "diffs"} or not isinstance(data["block"], str)
            or data["color"] not in COLORS or not isinstance(data["reason"], str) or not data["reason"].strip()
            or ("diffs" in data and not strings(data["diffs"]))):
        raise ToolError('文件必须是 {"block", "color", "reason", "diffs"?}，color 须是 green、yellow 或 red，diffs 须是字符串数组')
    bid = data["block"]
    with locked(ctx.store.path):
        issued = files.read_json(receipt)
        if issued["block"] != bid:
            raise ToolError(f"交稿文件是为 {issued['block']} 领取的，不能提交 {bid}")
        work = Comparisons(ctx, bid)
        work.require_inputs(bid)
        signature = work.signature(bid)
        if issued["comparison"] != signature:
            raise ToolError(f"{bid} 的比对输入已变化，请重新领取 packet")
        mark = work.marks.get(bid)
        diffs = data.get("diffs", [])
        if not (work.compared(bid) and mark["level"] == data["color"] and mark["reason"] == data["reason"]
                and mark["refs"].get("diffs", []) == diffs):
            records.put_marks(ctx.store, ctx.stage.name, ctx.harness["id"], [{
                "anchor": f"block:{bid}", "level": data["color"], "reason": data["reason"],
                "refs": {"comparison": signature, "diffs": diffs}}], "synopsis", [f"block:{bid}"], ctx.actor)
    return {"accepted": True, "block": bid}


def submit_text(data):
    return f"已入库 {data['block']} 的比对。运行 python ./synopsis-diff.py packet 领取下一块。"


def role():
    return Role("synopsis-diff", "梗概比对", {
        "brief": common.COMMANDS["brief"],
        "status": Command("查看可比对、等待梗概和已完成的块", status, text=status_text),
        "packet": Command("领取下一块待比对梗概，或查看指定块", packet, packet_args, packet_text),
        "submit": Command('提交比对 {"block", "color", "reason", "diffs"?}', submit, file_args, submit_text)})
