"""Small input-boundary helpers shared by commands and validators."""
import json
from pathlib import Path

from emt.errors import ToolError


def text_ok(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ToolError(f"无法读取 JSON {path}: {exc}") from exc


def check_fields(problems, data, required, optional=(), where=""):
    if not isinstance(data, dict):
        problems.append(f"{where}必须是 JSON 对象")
        return False
    missing = [k for k in required if k not in data]
    extra = sorted(set(data) - set(required) - set(optional))
    if missing:
        problems.append(f"{where}缺少字段: {', '.join(missing)}")
    if extra:
        problems.append(f"{where}多余字段: {', '.join(extra)}")
    return not missing

def check_refs(ctx, problems, refs, where, allowed=None):
    """Row ids must exist (and lie in ``allowed`` blocks when given); returns {row: block}."""
    if not refs or not strings(refs):
        problems.append(f"{where}refs 必须是非空的消息 id 数组")
        return {}
    located = ctx.store.row_blocks(refs)
    missing = [r for r in refs if r not in located]
    if missing:
        problems.append(f"{where}refs 中不存在的消息: {', '.join(missing)}")
    if allowed is not None:
        outside = [r for r in refs if r in located and located[r] not in allowed]
        if outside:
            problems.append(f"{where}refs 超出本块视野: {', '.join(outside)}")
    return located

def visible_chars(text):
    return sum(1 for ch in text if not ch.isspace())


def check_text(problems, value, label):
    if text_ok(value):
        return True
    problems.append(f"{label} 必须是非空字符串")
    return False


def check_strings(problems, value, label):
    if not strings(value):
        problems.append(f"{label} 必须是字符串数组")


def scope_problems(scope):
    if scope is None:
        return []
    if not isinstance(scope,dict) or set(scope)-{"global","rows","blocks","routes","speakers","tags","match"}:
        return ["applies_to 必须是包含 global、rows、blocks、routes、speakers、tags、match 的对象"]
    issues=[]
    for name,value in scope.items():
        if name=="global":
            good=type(value) is bool
        elif name=="match":
            good=isinstance(value,str) and bool(value)
        else:
            good=strings(value)
        if not good:
            issues.append(f"applies_to.{name} 类型无效")
    return issues


def rows_text(ctx, located):
    """{row id: source text} for ``located`` {row id: block}."""
    return {r["id"]: r["text"] for b in set(located.values()) for r in ctx.store.rows(b) if r["id"] in located}


def topic_of(problems, content):
    """The submission's topic key, or None with a problem."""
    from emt.paths import KEY
    topic = content.get("topic")
    if not isinstance(topic, str) or not KEY.fullmatch(topic):
        problems.append("topic 不能为空，不能含空白或 / \\ : #")
        return None
    return topic
