"""Merkle content hashes, with encoded fragments and subtree hashes shared within one operation.

A dict hashes its sorted (key, child hash) pairs and a list its child hashes in order, so values that
share parts (a document, a knowledge entry) hash those parts once per operation.
"""
from contextvars import ContextVar
from functools import lru_cache, wraps
from emt.serialization import dumps, hasher

_CURRENT = ContextVar("emt_hash_encoder", default=None)


def _field_name(name):
    encoded = name.encode("utf-8")
    return len(encoded).to_bytes(4, "big") + encoded


def _scalar_hash(value):
    return hasher(b"V" + dumps(value).encode("utf-8")).digest()


def _container_hash(content):
    return hasher(content).digest()


class Encoder:
    def __init__(self, limit=8192):
        self.field_name = lru_cache(limit)(_field_name)
        self.scalar_hash = lru_cache(limit, typed=True)(_scalar_hash)

    def merkle(self, value):
        if isinstance(value, dict):
            parts = (self.field_name(key) + self.merkle(child) for key, child in sorted(value.items()))
            return _container_hash(b"D" + b"".join(parts))
        if isinstance(value, (list, tuple)):
            return _container_hash(b"L" + b"".join(map(self.merkle, value)))
        return self.scalar_hash(value)


def _merkle_uncached(value):
    if isinstance(value, dict):
        parts = (_field_name(key) + _merkle_uncached(child) for key, child in sorted(value.items()))
        return _container_hash(b"D" + b"".join(parts))
    if isinstance(value, (list, tuple)):
        return _container_hash(b"L" + b"".join(map(_merkle_uncached, value)))
    return _scalar_hash(value)


def scoped(function):
    @wraps(function)
    def run(*args,**kwargs):
        if _CURRENT.get() is not None:
            return function(*args,**kwargs)
        token=_CURRENT.set(Encoder())
        try:
            return function(*args,**kwargs)
        finally:
            _CURRENT.reset(token)
    return run


def signature(value):
    encoder = _CURRENT.get()
    return (encoder.merkle(value) if encoder is not None else _merkle_uncached(value)).hex()
