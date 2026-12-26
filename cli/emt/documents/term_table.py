"""One editable YAML table per workspace, selected by source and target language."""
from functools import lru_cache
from pathlib import Path

from emt.consistency.inputs import forget, memo, value_signature
from emt.database.project_lock import locked
from emt.database.translations import language_of, normalize_language
from emt.documents import files
from emt.errors import Conflict, ToolError

LOCATION = Path("config/translation-terms.yaml")
PREFERENCE = Path("config/translation-terms-location.json")
HEADER = "# 跨项目共用，按源语言、目标语言组织。source 是原词，alias 给译者看，target 用于交稿还原。\n"


def workspace_path(project_dir):
    root = project_dir.parent.parent
    saved = files.read_json(root / PREFERENCE, {})
    if not isinstance(saved, dict) or not isinstance(saved.get("path", ""), str):
        raise ToolError(f"{root / PREFERENCE} 的 path 必须是文件路径")
    return root / (saved.get("path") or LOCATION)


def location(project_dir):
    return {"path": str(workspace_path(project_dir)),
            "default_path": str(project_dir.parent.parent / LOCATION),
            "project_workspace_path": str(project_dir.resolve().parent.parent / LOCATION)}


def _read(path, *, allow_missing):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        if allow_missing:
            return b""
        raise ToolError(f"找不到共享词表 {path}") from None
    except OSError as exc:
        raise ToolError(f"无法读取共享词表 {path}: {exc}") from exc


def validate(entries):
    if not isinstance(entries, list):
        raise ToolError("词表必须是数组")
    seen = set()
    for i, entry in enumerate(entries, 1):
        if (not isinstance(entry, dict) or set(entry) != {"source", "alias", "target"}
                or not all(isinstance(v, str) and v.strip() and v.splitlines() == [v]
                           and "⟦" not in v and "⟧" not in v for v in entry.values())):
            raise ToolError(f"第 {i} 项需要原词、替代说法和还原译词，均为单行且不能含 ⟦ 或 ⟧")
        if entry["source"] in seen:
            raise ToolError(f"第 {i} 项原词重复")
        seen.add(entry["source"])


@lru_cache(maxsize=8)
def _parse(content):
    import yaml
    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            result = super().construct_mapping(node, deep=deep)
            if len(result) != len(node.value):
                raise ToolError(f"第 {node.start_mark.line + 1} 行附近有重复键")
            return result

    data = yaml.load(content.decode("utf-8-sig"), Loader=Loader)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ToolError("词表顶层需要按源语言分组")
    for source, targets in data.items():
        if normalize_language(source) != source or not isinstance(targets, dict):
            raise ToolError("源语言必须是规范语言标签，其下按目标语言分组")
        for target, entries in targets.items():
            if normalize_language(target) != target:
                raise ToolError("目标语言必须是规范语言标签")
            validate(entries)
    return data


def _load(path, *, allow_missing):
    raw = _read(path, allow_missing=allow_missing)
    if not raw:
        return {}
    import yaml
    try:
        return _parse(raw)
    except (ValueError, yaml.YAMLError, ToolError) as exc:
        raise ToolError(f"无法读取共享词表 {path}: {exc}") from exc


def _active_path(store):
    return memo(store, "translation_terms_path", lambda: workspace_path(store.project_dir))


def _shared(store):
    path = _active_path(store)
    return memo(store, "shared_translation_terms", lambda: _load(path, allow_missing=path == store.project_dir.parent.parent / LOCATION))


def source_language(store):
    return normalize_language(files.project(store).get("source_language", "ja"))


def effective_entries(store, language):
    return _shared(store).get(source_language(store), {}).get(language, [])


def settings(store):
    source, target = source_language(store), language_of(store)
    entries = _shared(store).get(source, {}).get(target, [])
    path = str(_active_path(store))
    return {"path": path, "source_language": source, "language": target, "entries": entries,
            "token": value_signature([path, source, target, entries])}


def select_path(store, value, expected):
    root = store.project_dir.parent.parent
    path = (root / (value.strip() or LOCATION)).resolve()
    if path.suffix.lower() not in (".yaml", ".yml"):
        raise ToolError("请选择 .yaml 或 .yml 词表文件")
    with locked(root / PREFERENCE):
        if str(workspace_path(store.project_dir)) != expected:
            raise Conflict("共享词表位置已改变，请重新载入")
        default = root / LOCATION
        _load(path, allow_missing=path == default)
        files.write_json(root / PREFERENCE, {"path": "" if path == default else str(path)})
        forget(store)
        return location(store.project_dir)


def save(store, entries, expected):
    import yaml
    validate(entries)
    with locked(store.project_dir.parent.parent / PREFERENCE), locked(path := workspace_path(store.project_dir)):
        # A different project or process may have written another language pair.
        forget(store)
        current = settings(store)
        if expected != current["token"]:
            raise Conflict("共享词表已更新，请重新载入后编辑")
        if entries != current["entries"]:
            source, target = current["source_language"], current["language"]
            data = _shared(store)
            updated = {**data, source: {**data.get(source, {}), target: entries}}
            files.write(path, HEADER + yaml.safe_dump(updated, allow_unicode=True, sort_keys=False, default_flow_style=None))
            forget(store)
        return settings(store)
