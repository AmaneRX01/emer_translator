"""Board stances and outcomes are bound to the item's content, not to its blocking flag."""
from emt.database import records


def test_blocking_flag_keeps_stances_and_content_edits_void_them(store):
    s = store
    iid = records.board_add(s, "translate", "block:b1", "question", "桥", "怎么译", "h", False)
    item = records.board_edit(s, iid, 1, {"status": "resolved", "resolution": "译作桥"}, "user")
    records.board_message(s, iid, "h", "agree", "", actor="harness:h")
    stance = records.board_messages(s, iid)[-1]["item_signature"]
    item = records.board_edit(s, iid, item["rev"], {"blocking": True}, "user")
    assert item["rev"] == 2 and records.board_signature(item) == stance
    item = records.board_edit(s, iid, item["rev"], {"resolution": "译作大桥"}, "user")
    assert item["rev"] == 3 and records.board_signature(item) != stance
