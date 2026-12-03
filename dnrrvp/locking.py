"""Nonblocking process locks on local files, for POSIX and Windows."""

import os

LOCK_EX = 2
LOCK_NB = 4
LOCK_UN = 8


def flock(file, operation):
    if os.name != "nt":
        import fcntl

        return fcntl.flock(file, operation)

    import errno
    import msvcrt

    # Reserve byte zero, including when the lock file is initially empty.
    if os.fstat(file.fileno()).st_size == 0:
        file.write("\0")
        file.flush()
    file.seek(0)
    mode = msvcrt.LK_UNLCK if operation == LOCK_UN else msvcrt.LK_NBLCK
    try:
        msvcrt.locking(file.fileno(), mode, 1)
    except OSError as exc:
        if operation != LOCK_UN and exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise BlockingIOError(exc.errno, str(exc)) from exc
        raise
