"""A liveness check that never sends a terminating signal on Windows."""

import os


def process_is_running(pid: int) -> bool:
    """Return False only when there is evidence the recorded owner is gone."""
    if pid <= 0 or pid > 0xFFFFFFFF:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, OverflowError):
            return False
        except PermissionError:
            return True
        return True

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait.restype = wintypes.DWORD
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    synchronize, invalid_parameter, signaled = 0x00100000, 87, 0
    handle = open_process(synchronize, False, pid)
    if not handle:
        return ctypes.get_last_error() != invalid_parameter
    try:
        return wait(handle, 0) != signaled
    finally:
        close(handle)
