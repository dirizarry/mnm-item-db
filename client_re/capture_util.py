"""Shared capture helpers: atomic JSON writes + a single-writer lock.

Concurrent/interrupted json.dump() to the same file corrupts it (byte-interleave
or truncation). All capture writers go through atomic_write_json (write temp +
os.replace = all-or-nothing), and capture entrypoints take single_writer_lock so
two processes can't write the same feeds at once.
"""
import json, os, sys, contextlib

_LOCK_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'data', 'client', '.locks')


def atomic_write_json(path, data):
    """Write JSON to `path` atomically (temp file in same dir + os.replace)."""
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    tmp = '%s.tmp.%d' % (path, os.getpid())
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)   # atomic on Windows + POSIX


def load_json(path, default=None):
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception:
        return {} if default is None else default


def _pid_alive(pid):
    if not pid:
        return False
    try:
        if sys.platform == 'win32':
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFO
            if h:
                ctypes.windll.kernel32.CloseHandle(h)
                return True
            return False
        os.kill(pid, 0)
        return True
    except Exception:
        return False


@contextlib.contextmanager
def single_writer_lock(name='mnm-capture'):
    """Refuse to start if another live capture writer holds the lock (prevents the
    multi-writer corruption). Stale locks (dead PID) are reclaimed."""
    os.makedirs(_LOCK_DIR, exist_ok=True)
    lock = os.path.join(_LOCK_DIR, name + '.lock')
    if os.path.exists(lock):
        try:
            other = int(open(lock).read().strip() or 0)
        except Exception:
            other = 0
        if _pid_alive(other) and other != os.getpid():
            raise SystemExit(
                "Another capture writer is running (pid %s, lock %s). "
                "Run a single capture process (capture_all.py). "
                "If that's wrong, delete the lock file." % (other, lock))
    with open(lock, 'w') as f:
        f.write(str(os.getpid()))
    try:
        yield
    finally:
        try:
            if os.path.exists(lock) and int(open(lock).read().strip() or 0) == os.getpid():
                os.remove(lock)
        except Exception:
            pass
