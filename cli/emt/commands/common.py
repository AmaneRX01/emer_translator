"""Shared command I/O and project opening."""
from emt.database import Store
from emt.errors import ToolError

def open_store(layout, name, create=False):
    db = layout.db(name)
    if create and db.exists():
        raise ToolError(f"项目 {name} 已存在: {db}")
    return Store(db, create=create)
