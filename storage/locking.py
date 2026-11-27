"""Process-owned file locks, automatically released when the process exits."""
from contextlib import contextmanager
import errno
import os

if os.name == "nt":
    import msvcrt
else:
    import fcntl


@contextmanager
def file_lock(path, *, wait=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if os.name == "nt":
            handle.seek(0)
            mode = msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK
            try:
                msvcrt.locking(handle.fileno(), mode, 1)
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EDEADLK, errno.EAGAIN):
                    raise
                raise BlockingIOError("另一个管理命令正在运行") from exc
        else:
            flags = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(handle, flags)
        yield
