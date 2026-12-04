import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys
from typing import Any, Callable, Optional

ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9


@dataclass
class SingleInstanceGuard:
    """Tracks OS mutex handle preventing multiple GUI/tray instances from running at once."""

    handle: Optional[int]
    already_running: bool
    _close_fn: Optional[Callable[[Any], Any]] = None

    def release(self) -> None:
        if self.handle and self._close_fn is not None:
            try:
                self._close_fn(self.handle)
            except Exception:
                pass
            finally:
                self.handle = None


def focus_existing_window(window_title: str, *, user32: Optional[Any] = None) -> bool:
    """Restore and focus an already-running window matching window_title, if present."""
    if user32 is None and sys.platform != "win32":
        return False
    try:
        u32 = user32 or ctypes.WinDLL("user32", use_last_error=True)
        if user32 is None:
            u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            u32.FindWindowW.restype = wintypes.HWND
            u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            u32.ShowWindow.restype = wintypes.BOOL
            u32.SetForegroundWindow.argtypes = [wintypes.HWND]
            u32.SetForegroundWindow.restype = wintypes.BOOL
        hwnd = u32.FindWindowW(None, window_title)
        if hwnd:
            u32.ShowWindow(hwnd, SW_RESTORE)
            u32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def acquire_single_instance(
    mutex_name: str,
    window_title: str,
    *,
    kernel32: Optional[Any] = None,
    user32: Optional[Any] = None,
    get_last_error: Optional[Callable[[], int]] = None,
) -> SingleInstanceGuard:
    """Acquire a named Windows mutex; detect ERROR_ALREADY_EXISTS and focus existing window."""
    if kernel32 is None and sys.platform != "win32":
        return SingleInstanceGuard(handle=None, already_running=False)

    try:
        k32 = kernel32 or ctypes.WinDLL("kernel32", use_last_error=True)
        if kernel32 is None:
            k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            k32.CreateMutexW.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

        err_fn = get_last_error or ctypes.get_last_error
        handle = k32.CreateMutexW(None, False, mutex_name)
        last_error = int(err_fn())

        if last_error == ERROR_ALREADY_EXISTS:
            if handle:
                try:
                    k32.CloseHandle(handle)
                except Exception:
                    pass
            focus_existing_window(window_title, user32=user32)
            return SingleInstanceGuard(handle=None, already_running=True)

        if not handle:
            return SingleInstanceGuard(handle=None, already_running=False)

        return SingleInstanceGuard(
            handle=int(handle),
            already_running=False,
            _close_fn=k32.CloseHandle,
        )
    except Exception:
        return SingleInstanceGuard(handle=None, already_running=False)
