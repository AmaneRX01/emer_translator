"""Serialize project writes that span the database and project files."""
from contextlib import contextmanager
import os
from pathlib import Path
import threading
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from emt.errors import ToolError

_HELD = threading.local()


def _acquire(lock):
    lock.parent.mkdir(parents=True, exist_ok=True)
    handle = lock.open("a+b")
    if handle.tell() == 0:
        handle.write(b"0")
        handle.flush()
    deadline = time.monotonic() + 30
    while True:
        handle.seek(0)
        try:
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except OSError:
            if time.monotonic() >= deadline:
                handle.close()
                raise ToolError("项目正在写入，请稍后重试") from None
            time.sleep(0.05)


@contextmanager
def locked(base):
    """Re-entrant within a thread, with release on the last holder's exit."""
    lock = Path(base).resolve().with_suffix(".lock")
    held = getattr(_HELD, "paths", None)
    if held is None:
        held = _HELD.paths = {}
    if lock not in held:
        held[lock] = [0, _acquire(lock)]
    entry = held[lock]
    entry[0] += 1
    try:
        yield
    finally:
        entry[0] -= 1
        if not entry[0]:
            del held[lock]
            entry[1].close()
