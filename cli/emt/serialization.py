"""Canonical serialization and the content hash shared across business modules."""
from datetime import datetime, timezone
import hashlib
import json


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

def hasher(data=b""):
    """The one content hash of the project: 64-bit BLAKE2b."""
    return hashlib.blake2b(data, digest_size=8)

def digest(*parts):
    h = hasher()
    for part in parts:
        h.update(part if isinstance(part, bytes) else str(part).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()
