"""Current database-owned knowledge, filtered by the reader's story path."""
from emt.consistency.inputs import memo


def live(store, prefix):
    """{name: current item} of every live ``<prefix>:<name>`` entry."""
    return memo(store, ("live", prefix), lambda: {i["key"].split(":", 1)[1]: i for i in store.knowledge_items(prefix + ":")})


def visible(data, seen, whole=False):
    """Without ``visibility`` an entry is visible only to whole-work readers."""
    visibility=data.get("visibility") if isinstance(data,dict) else None
    if not visibility:
        return whole
    return bool(visibility.get("spoiler_free") or visibility.get("reveal_after") in seen or whole)


class View:
    def __init__(self,store,seen=None,*,include_origins=True):
        from emt.consistency.inputs import with_origins
        self.store=store
        self.seen=with_origins(store,seen) if seen is not None and include_origins else seen

    def _all(self,prefix):
        return {name:item["data"] for name,item in live(self.store,prefix).items()}

    def entries(self,prefix):
        return {key:data for key,data in self._all(prefix).items() if visible(data,self.seen or set(),self.seen is None)}

    def terms(self):
        return self._all("term")

    def synopsis(self,block):
        item = live(self.store, "synopsis").get(block)
        return item["data"] if item else None
