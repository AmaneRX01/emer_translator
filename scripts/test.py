"""Run the repository tests with a wall-clock limit, including collection and teardown."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
MAX_SECONDS = 120


def stop_run(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        # The worker holds the only handle to its kill-on-close Job Object.
        process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait(timeout=5)


def windows_worker(args):
    """Put pytest and its descendants in a private job before starting any tests."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
        ]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io_counters", ctypes.c_uint64 * 6),
                    ("memory_limits_and_peaks", ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)  # Non-inheritable; Windows closes it on worker exit.
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(-1)):  # current process
        raise ctypes.WinError(ctypes.get_last_error())

    sys.path[0] = str(ROOT)
    import pytest
    return pytest.main(args)


def main(args):
    entry = [str(Path(__file__).resolve()), "--windows-worker"] if os.name == "nt" else ["-m", "pytest"]
    command = [sys.executable, *entry, "-q", "--durations=10", "-o", "faulthandler_timeout=10", *args]
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    start = time.monotonic()
    process = subprocess.Popen(command, cwd=ROOT, **group)
    try:
        return process.wait(timeout=MAX_SECONDS)
    except subprocess.TimeoutExpired:
        print(f"Test budget of {MAX_SECONDS}s exceeded. Stopping this run. Profile the slow test or fixture.",
              file=sys.stderr, flush=True)
        stop_run(process)
        return 124
    except KeyboardInterrupt:
        stop_run(process)
        return 130
    finally:
        print(f"Test wall time: {time.monotonic() - start:.2f}s", flush=True)


if __name__ == "__main__":
    if os.name == "nt" and sys.argv[1:2] == ["--windows-worker"]:
        raise SystemExit(windows_worker(sys.argv[2:]))
    raise SystemExit(main(sys.argv[1:]))
