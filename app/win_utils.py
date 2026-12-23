from __future__ import annotations

import ctypes
import time
from typing import Any, Callable, Dict, List, Optional

import win32api
import win32con
import win32gui
import win32process

from app.diagnostics import describe_window, list_windows

HELPER_EXES = {
    "cmd.exe",
    "conhost.exe",
    "openconsole.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "powershell_ise.exe",
    "pwsh.exe",
    "python.exe",
    "pythonw.exe",
    "explorer.exe",
    "code.exe",
    "notepad.exe",
    "sublime_text.exe",
}


def enable_dpi_awareness() -> str:
    """Set per-monitor DPI awareness before any GUI/pyautogui calls."""
    try:
        hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return f"SetProcessDpiAwareness(2) hr={hr}"
    except Exception as exc:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            return f"SetProcessDPIAware fallback (shcore failed: {exc})"
        except Exception as exc2:
            return f"failed: {exc}; fallback failed: {exc2}"


SHELL_OVERLAY_EXES = {
    "searchapp.exe",
    "searchhost.exe",
    "searchui.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
}
SHELL_OVERLAY_TITLES = {
    "search",
    "start",
    "windows search",
}


def is_helper_window(info: Dict[str, Any]) -> bool:
    exe = (info.get("exe") or "").lower()
    class_name = (info.get("class_name") or "").lower()
    return exe in HELPER_EXES or class_name == "consolewindowclass"


def is_shell_overlay(info: Optional[Dict[str, Any]]) -> bool:
    """Return True if the window is the Windows Start/Search overlay."""
    if not info:
        return False
    exe = (info.get("exe") or "").lower()
    title = (info.get("title") or "").strip().lower()
    class_name = (info.get("class_name") or "").lower()
    if exe in SHELL_OVERLAY_EXES:
        return True
    if class_name == "windows.ui.core.corewindow" and title in SHELL_OVERLAY_TITLES:
        return True
    return title in SHELL_OVERLAY_TITLES and exe in ("searchapp.exe", "searchhost.exe")


def is_kodi_window(info: Dict[str, Any]) -> bool:
    if is_helper_window(info):
        return False
    exe = (info.get("exe") or "").lower()
    title = (info.get("title") or "").strip().lower()
    class_name = (info.get("class_name") or "").lower()
    if exe == "kodi.exe":
        return True
    return class_name == "kodi" and title == "kodi"


def is_netflix_window(info: Dict[str, Any]) -> bool:
    if is_helper_window(info):
        return False
    exe = (info.get("exe") or "").lower()
    title = (info.get("title") or "").lower()
    if exe == "netflix.exe":
        return True
    return "netflix" in title and exe in ("msedge.exe", "applicationframehost.exe")


def is_edge_app_window(info: Dict[str, Any], title_keyword: Optional[str] = None) -> bool:
    if is_helper_window(info):
        return False
    if (info.get("exe") or "").lower() != "msedge.exe":
        return False
    if not title_keyword:
        return True
    return title_keyword.lower() in (info.get("title") or "").lower()


def wait_for_window(
    predicate: Callable[[Dict[str, Any]], bool],
    timeout: float = 15.0,
    poll: float = 0.25,
) -> Optional[Dict[str, Any]]:
    """Poll visible top-level windows until one matches predicate."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            for info in list_windows(include_untitled=False, include_invisible=False):
                if predicate(info):
                    return info
        except Exception:
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(poll, remaining))


def _wait_for_foreground(hwnd: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.02)
    return win32gui.GetForegroundWindow() == hwnd


def _attempt_method(hwnd: int, method: str) -> None:
    if method == "setforeground":
        win32gui.SetForegroundWindow(hwnd)
        return

    if method == "alt":
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        time.sleep(0.05)
        try:
            win32gui.SetForegroundWindow(hwnd)
        finally:
            win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        return

    if method == "attach":
        current_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        foreground = win32gui.GetForegroundWindow()
        foreground_tid = (
            win32process.GetWindowThreadProcessId(foreground)[0] if foreground else 0
        )
        target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
        attached: List[int] = []
        for tid in {foreground_tid, target_tid}:
            if tid and tid != current_tid:
                try:
                    win32process.AttachThreadInput(current_tid, tid, True)
                    attached.append(tid)
                except Exception:
                    pass
        try:
            win32gui.BringWindowToTop(hwnd)
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            try:
                win32gui.SetFocus(hwnd)
            except Exception:
                pass
        finally:
            for tid in attached:
                try:
                    win32process.AttachThreadInput(current_tid, tid, False)
                except Exception:
                    pass
        return

    if method == "topmost":
        flags = (
            win32con.SWP_NOMOVE
            | win32con.SWP_NOSIZE
            | win32con.SWP_SHOWWINDOW
        )
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        try:
            win32gui.BringWindowToTop(hwnd)
        except Exception:
            pass
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        return

    if method == "switch":
        switch = ctypes.windll.user32.SwitchToThisWindow
        switch.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        switch.restype = None
        switch(ctypes.c_void_p(hwnd), True)
        return

    raise ValueError(f"Unknown activation method: {method}")


def activate_window(
    hwnd: int,
    maximize: bool = False,
    timeout: float = 0.8,
) -> Dict[str, Any]:
    """Bring a top-level window to the foreground without toggling it off.

    Skips SetForegroundWindow when already foreground to avoid minimize/toggle.
    Returns a result dict with success, method_used, and attempts.
    """
    result: Dict[str, Any] = {
        "hwnd": hwnd,
        "success": False,
        "method_used": None,
        "attempts": [],
    }
    if not hwnd or not win32gui.IsWindow(hwnd):
        result["attempts"].append("invalid_hwnd")
        return result

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        result["attempts"].append("restore_minimized")
        time.sleep(0.05)

    if win32gui.GetForegroundWindow() == hwnd:
        if maximize and not win32gui.IsZoomed(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        result["success"] = True
        result["method_used"] = "already_foreground"
        return result

    for method in ("setforeground", "alt", "attach", "topmost", "switch"):
        try:
            _attempt_method(hwnd, method)
        except Exception as exc:
            result["attempts"].append(f"{method}:error:{exc}")
            continue
        if _wait_for_foreground(hwnd, timeout=0.35):
            result["attempts"].append(f"{method}:ok")
            result["success"] = True
            result["method_used"] = method
            if maximize and not win32gui.IsZoomed(hwnd):
                try:
                    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                except Exception:
                    pass
            return result
        result["attempts"].append(f"{method}:failed")

    return result


def _send_key(vk: int) -> None:
    win32api.keybd_event(vk, 0, 0, 0)
    time.sleep(0.04)
    win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)


def dismiss_shell_overlay() -> Dict[str, Any]:
    """Dismiss Windows Start/Search if it is foreground so target activation can work.

    The Start/Search overlay holds Windows foreground-lock rights and causes
    SetForegroundWindow to fail for background automation processes.
    """
    result: Dict[str, Any] = {"attempted": False, "success": True, "actions": []}
    fg = win32gui.GetForegroundWindow()
    if not fg:
        return result
    try:
        info = describe_window(fg)
    except Exception:
        return result
    if not is_shell_overlay(info):
        return result

    result["attempted"] = True
    result["initial"] = {
        "hwnd": info.get("hwnd_hex"),
        "title": info.get("title"),
        "exe": info.get("exe"),
    }
    for action, vk in (("escape", win32con.VK_ESCAPE), ("win", win32con.VK_LWIN)):
        try:
            _send_key(vk)
            result["actions"].append(action)
        except Exception as exc:
            result["actions"].append(f"{action}:error:{exc}")
        time.sleep(0.35)
        fg = win32gui.GetForegroundWindow()
        try:
            info = describe_window(fg) if fg else None
        except Exception:
            info = None
        if not is_shell_overlay(info):
            result["success"] = True
            result["after"] = {
                "hwnd": (info or {}).get("hwnd_hex"),
                "title": (info or {}).get("title"),
                "exe": (info or {}).get("exe"),
            }
            return result

    # Last resort: ask the overlay window to close. The shell recreates it.
    try:
        fg = win32gui.GetForegroundWindow()
        info = describe_window(fg) if fg else None
        if fg and is_shell_overlay(info):
            win32gui.PostMessage(fg, win32con.WM_CLOSE, 0, 0)
            result["actions"].append("wm_close")
            time.sleep(0.35)
    except Exception as exc:
        result["actions"].append(f"wm_close:error:{exc}")

    fg = win32gui.GetForegroundWindow()
    try:
        info = describe_window(fg) if fg else None
    except Exception:
        info = None
    result["success"] = not is_shell_overlay(info)
    result["after"] = {
        "hwnd": (info or {}).get("hwnd_hex"),
        "title": (info or {}).get("title"),
        "exe": (info or {}).get("exe"),
    }
    return result


def ensure_foreground(
    hwnd: int,
    timeout: float = 4.0,
    stable_for: float = 0.4,
) -> Dict[str, Any]:
    """Bring a window foreground and verify it stays foreground.

    Retries activation methods and requires the window to remain foreground for
    `stable_for` seconds. Falls back to a minimize/restore cycle if earlier
    attempts fail, since restoring can reacquire foreground under Windows
    foreground-lock rules.
    """
    result: Dict[str, Any] = {
        "hwnd": hwnd,
        "success": False,
        "method_used": None,
        "attempts": [],
        "rounds": 0,
    }
    if not hwnd or not win32gui.IsWindow(hwnd):
        result["attempts"].append("invalid_hwnd")
        return result

    deadline = time.monotonic() + timeout
    round_number = 0
    while time.monotonic() < deadline:
        round_number += 1
        result["rounds"] = round_number
        if not win32gui.IsWindow(hwnd):
            result["attempts"].append(f"round{round_number}:window_gone")
            break

        overlay = dismiss_shell_overlay()
        if overlay.get("attempted"):
            result["attempts"].append(
                f"round{round_number}:overlay_dismiss:success={overlay.get('success')}:"
                f"actions={overlay.get('actions')}:initial={overlay.get('initial')}:"
                f"after={overlay.get('after')}"
            )

        if win32gui.GetForegroundWindow() == hwnd:
            stable_start = time.monotonic()
            lost = False
            while time.monotonic() - stable_start < stable_for:
                time.sleep(0.05)
                if not win32gui.IsWindow(hwnd) or win32gui.GetForegroundWindow() != hwnd:
                    lost = True
                    result["attempts"].append(
                        f"round{round_number}:foreground_lost_during_stability"
                    )
                    break
            if not lost:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    result["attempts"].append(f"round{round_number}:restore_after_stable")
                result["success"] = True
                result["method_used"] = result.get("method_used") or "already_foreground"
                return result

        activation = activate_window(hwnd)
        for attempt in activation.get("attempts", []):
            result["attempts"].append(f"round{round_number}:{attempt}")
        if activation.get("success"):
            result["method_used"] = activation.get("method_used")
        elif overlay.get("attempted") and not overlay.get("success"):
            # Start/Search is still foreground and known to block activation;
            # stop retrying Win32 methods so the caller can try taskbar fallback.
            result["attempts"].append(
                f"round{round_number}:overlay_still_blocking"
            )
            break

        # After the first failed round, try a minimize/restore cycle to break
        # Windows foreground-lock contention. This is last-resort only.
        if (
            round_number >= 2
            and win32gui.IsWindow(hwnd)
            and not win32gui.IsIconic(hwnd)
            and win32gui.GetForegroundWindow() != hwnd
        ):
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                time.sleep(0.08)
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                result["attempts"].append(f"round{round_number}:minimize_restore")
                if _wait_for_foreground(hwnd, timeout=0.5):
                    result["method_used"] = "minimize_restore"
            except Exception as exc:
                result["attempts"].append(
                    f"round{round_number}:minimize_restore_error:{exc}"
                )

        time.sleep(0.1)

    result["success"] = False
    try:
        fg = win32gui.GetForegroundWindow()
        if fg:
            fg_info = describe_window(fg)
            result["final_foreground"] = {
                "hwnd": fg_info.get("hwnd_hex"),
                "title": fg_info.get("title"),
                "exe": fg_info.get("exe"),
                "class_name": fg_info.get("class_name"),
            }
    except Exception:
        pass
    return result
