"""Task plans shared by stage 6 compose (``rewrite:compose``, per channel) and stage 8 adapt (``adapt:adapt``,
per edition): each task names its group and the blocks it reads; each group names a harness per role."""
from functools import cached_property

from emt.errors import ToolError


def channel_in_block(channel, block):
    return {**channel, **((channel.get("assignments") or {}).get(block) or {})}


def normalizer_channel(plan, hid, block):
    return next((c for c in (plan or {}).get("data", {}).get("channels", [])
                 if channel_in_block(c, block).get("normalize") == hid), None)


def require_role(store, hid, stage, role, owner):
    """``hid`` must name an active ``stage`` harness registered for ``role``; ``owner`` labels the error."""
    reg = store.harness(hid) if isinstance(hid, str) and hid else None
    if reg is None or reg["status"] != "active" or reg["stage"] != stage or reg["data"].get("role") != role:
        raise ToolError(f"{owner}.{role} 必须是 {stage} 阶段 {role} 角色的启用中 harness")
    return reg


def format_prose(speakers, row_groups, body_of, *, marked=()):
    """Render grouped rows as continuous prose: ``称呼：正文`` for named speakers."""
    from emt.stages import common
    blocks = []
    for rows in row_groups:
        lines = []
        continued = {r["continuation_of"] for r in rows if r.get("continuation_of")}
        for r in rows:
            body = body_of(r)
            if body is None:
                continue
            if r.get("segments"):
                # Source offsets cannot be used to cut the translation. Give only the ordered voices.
                voices = []
                for seg in r["segments"]:
                    speaker = common.speaker_name(speakers, seg if "speaker_id" in seg else {**r, **seg})
                    voices.append(seg["type"] + (f"·{speaker}" if speaker != "无名牌" else ""))
                line = "[混合声口 " + " → ".join(voices) + "] " + body
            else:
                name = common.speaker_name(speakers, r)
                line = body if name == "无名牌" else f"{name}：{body}"
            if r["id"] in continued or r["id"] in marked:
                line = f"[{r['id']}] " + line
            if r.get("continuation_of"):
                line = f"[续接 {r['continuation_of']}] " + line
            lines.append(line)
        if lines:
            blocks.append("\n\n".join(lines))
    return "\n\n".join(blocks)


def next_task_id(ids, base, suffix="+"):
    """``base``, extended by ``suffix`` until it is not in ``ids``; the id is added to ``ids``."""
    tid = base
    while tid in ids:
        tid += suffix
    ids.add(tid)
    return tid


class TaskPlan:
    """One stored plan, read for one operation (active blocks are loaded once). Subclasses name the task's
    group field (``GROUP``), its blocks (``task_blocks``) and its group's settings (``group``)."""
    GROUP = None

    def __init__(self, store, key, missing):
        self.store = store
        item = store.config_item(key)
        if item is None:
            raise ToolError(missing)
        self.data = item["data"]

    @cached_property
    def blocks(self):
        """Every active block in play order."""
        return self.store.blocks()

    @cached_property
    def active(self):
        return {b["id"] for b in self.blocks}

    def task_blocks(self, task):
        raise NotImplementedError

    def group(self, task):
        raise NotImplementedError

    def tasks(self, gid=None):
        """Tasks (of group ``gid``) whose blocks are all active."""
        return [t for t in self.data["tasks"]
                if (gid is None or t[self.GROUP] == gid) and set(self.task_blocks(t)) <= self.active]

    def assigned(self, hid, role):
        return [t for t in self.tasks() if self.group(t).get(role) == hid]

    def assignment(self, tid, hid, role):
        tasks = self.assigned(hid, role)
        task = next((t for t in tasks if t["id"] == tid), None)
        if task is None:
            raise ToolError(f"本目录没有任务 {tid}；可用：{' '.join(t['id'] for t in tasks)}")
        return task, self.group(task)


# ---- role command helpers ----------------------------------------------------------

def task_args(parser):
    parser.add_argument("task", help="任务 id（status 列出）")


def submit_args(parser, expected=None):
    """``task file``, plus ``--expected-inputs`` (helped by ``expected``) when given."""
    parser.add_argument("task")
    parser.add_argument("file", help="本目录内的文件")
    if expected:
        parser.add_argument("--expected-inputs", help=expected)


def status_text(*columns):
    """A status renderer: task id, the task's ``columns`` (lists joined by spaces), then its state."""
    def text(data):
        cell = lambda v: " ".join(v) if isinstance(v, list) else str(v)
        return "\n".join(" | ".join([t["id"], *(cell(t[c]) for c in columns), t["state"]]) for t in data["tasks"])
    return text


def result_text(data):
    from emt.stages import common
    if not data["accepted"]:
        return f"未入库 {data['task']}：\n" + common.problems_text(data["problems"])
    lines = [f"已入库 {data['task']}" + (f"：{' '.join(data['blocks'])}" if data.get("blocks") else "")]
    lines += common.signal_lines(data.get("signals", []))
    return "\n".join(lines)
