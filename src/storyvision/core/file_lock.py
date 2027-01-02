"""Cross-process exclusive locks on stable files; never remove or replace them.

POSIX uses flock so the GPU lock also coordinates with existing shell tools.
Windows locks a byte beyond normal metadata, leaving the metadata readable.
Callers must open the file for writing, hold it open, and release or close it.
"""

from __future__ import annotations

import errno
import os
import time

if os.name == "nt":  # exercised on the Windows runner
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _LOCK_OFFSET = 1 << 20
    _ERROR_LOCK_VIOLATION = 33
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _lock_file = _kernel.LockFile
    _unlock_file = _kernel.UnlockFile
    for _call in (_lock_file, _unlock_file):
        _call.argtypes = [wintypes.HANDLE, *(wintypes.DWORD,) * 4]
        _call.restype = wintypes.BOOL

    def lock_fd(fd: int, *, blocking: bool = True) -> None:
        handle = msvcrt.get_osfhandle(fd)
        while not _lock_file(handle, _LOCK_OFFSET, 0, 1, 0):
            error = ctypes.get_last_error()
            if error != _ERROR_LOCK_VIOLATION:
                raise ctypes.WinError(error)
            if not blocking:
                raise BlockingIOError(errno.EAGAIN, "file lock is already held")
            time.sleep(0.05)

    def unlock_fd(fd: int) -> None:
        if not _unlock_file(msvcrt.get_osfhandle(fd), _LOCK_OFFSET, 0, 1, 0):
            raise ctypes.WinError(ctypes.get_last_error())


else:
    import fcntl

    def lock_fd(fd: int, *, blocking: bool = True) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))

    def unlock_fd(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
