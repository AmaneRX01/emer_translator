"""Which earlier blocks a translation packet shows, and that harness output is text, never JSON."""
import json

import pytest

from emt.consistency.inputs import NEAR_BLOCKS, SYNOPSIS_BLOCKS, packet_context, visible_parents


class Blocks:
    """A small store over blocks declared as {id: visible}, with one short row per block."""

    def __init__(self, visible):
        self.data = [{"id": b, "visible": v, "row_count": 1} for b, v in visible.items()]

    def blocks(self):
        return self.data

    def block(self, bid):
        return next((b for b in self.data if b["id"] == bid), None)

    def rows(self, bid, offset=0, limit=1):
        return [{"id": bid, "text": bid}][offset:offset + limit]


def chain(names, before=()):
    """Each block sees ``before`` and every earlier block of the chain."""
    seen, out = list(before), {}
    for name in names:
        out[name] = list(seen)
        seen.append(name)
    return out


def test_linear_story_summarizes_only_the_nearest_blocks():
    names = [f"b{i:02d}" for i in range(1, 21)]
    store = Blocks(chain(names))
    assert visible_parents(store, "b20") == ["b19"]
    near, summarized = packet_context(store, "b20", names[:-1])
    assert list(near) == names[16:19] and len(near) == NEAR_BLOCKS
    assert summarized == names[16 - SYNOPSIS_BLOCKS:16]


def test_summaries_follow_the_visibility_dag_across_branches():
    trunk = [f"t{i:02d}" for i in range(1, 15)]
    left, right = ["l1", "l2"], ["r1", "r2", "r3"]
    visible = {**chain(trunk), **chain(left, trunk), **chain(right, trunk)}
    visible["join"] = trunk + left + right
    store = Blocks(visible)
    assert visible_parents(store, "join") == ["r3", "l2"]
    earlier = trunk + left + right
    near, summarized = packet_context(store, "join", earlier)
    # Source order puts the right branch last; the left branch is still one step back along the DAG.
    assert list(near) == ["r1", "r2", "r3"]
    assert summarized == trunk[-8:] + left
    assert len(summarized) == SYNOPSIS_BLOCKS


def test_short_history_summarizes_everything_before_the_near_blocks():
    names = ["a", "b", "c", "d", "e"]
    near, summarized = packet_context(Blocks(chain(names)), "e", names[:-1])
    assert list(near) == ["b", "c", "d"] and summarized == ["a"]


def test_blocks_outside_the_permitted_list_are_never_summarized():
    names = [f"b{i:02d}" for i in range(1, 9)]
    permitted = [b for b in names[:-1] if b != "b02"]
    _, summarized = packet_context(Blocks(chain(names)), "b08", permitted)
    assert "b02" not in summarized and summarized == ["b01", "b03", "b04"]


def test_harness_text_never_falls_back_to_json():
    from emt.main import render
    from emt.stages import Command
    text, code = render(({"items": [{"key": "rule:a", "data": {"note": "多行\n说明", "rows": ["1:0"]}}]}, 1),
                        Command("无专门排版", None))
    assert code == 1 and "{" not in text and "多行" in text
    with pytest.raises(ValueError):
        json.loads(text)


def test_translation_packet_sections_are_plain_text():
    from emt.stages.channel import packet_text
    text = packet_text({
        "block": {"id": "b9"}, "task": {}, "target_language": "zh-Hans",
        "tags": [{"tag": "night", "label": "夜", "kind": "content"}], "briefing": [], "binding_policy": "enforce",
        "source": [{"id": "9:0", "type": "mixed", "speaker_id": "001", "speaker_name": "クゥ", "text": "橋だ。走れ",
                    "segments": [{"start": 0, "end": 3, "type": "dialogue", "speaker_id": "001"},
                                 {"start": 3, "end": 5, "type": "narration"}]}],
        "near": [], "synopsis": [{"block": "b1", "summary": "过桥。"}],
        "glossary": [], "board": [],
        "rules": [{"note": "沿用", "rows": ["9:0"], "members": [{"id": "9:0", "quote": "橋"}],
                   "reveal": {"after": "b10", "routes": ["left"]}, "target": {"status": "binding", "text": "桥"},
                   "binding_rows": ["9:0"]}]})
    assert "{" not in text.split("按原文行 ID")[0] and '"' not in text.split("按原文行 ID")[0]
    assert "标签：夜(night)" in text and "binding_policy" not in text and "enforce" not in text
    assert "# synopsis\nb1 | 过桥。" in text
    assert "[分段 dialogue | 001] 橋だ。" in text and "[分段 narration | 001] 走れ" in text
    assert text.count("走れ") == 1
    assert "相关原文：9:0「橋」" in text and "揭示条件：揭示于 b10；路线 left" in text and "定文（9:0）：桥" in text
    ignored = packet_text({"block": {"id": "b9"}, "binding_policy": "ignore"})
    assert "本块允许偏离定文。" in ignored
