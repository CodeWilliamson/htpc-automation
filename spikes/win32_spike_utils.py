from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import win32api
import win32con
import win32gui
import win32process

from app.diagnostics import describe_window, list_windows

# Windows that should never be treated as a target app (consoles, the Python
# process running the spike, editors, Explorer folder windows, etc.). This is
# especially important when a title search matches a command line containing
# words like "kodi" or "netflix".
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

# Preset matchers for the target HTPC apps.
APP_PRESETS = {
    "kodi": {"exe": "kodi.exe"},
    "netflix": {"exe": "msedge.exe", "title": "netflix"},
    "sportsnet": {"exe": "msedge.exe", "title": "sportsnet"},
    "rogers": {"exe": "msedge.exe", "title": "rogers"},
    "edge": {"exe": "msedge.exe"},
}


def is_helper_window(info: Dict[str, Any]) -> bool:
    exe = (info.get("exe") or "").lower()
    class_name = (info.get("class_name") or "").lower()
    if exe in HELPER_EXES:
        return True
    if class_name == "consolewindowclass":
        return True
    return False


def enable_dpi_awareness() -> str:
    """Best-effort per-monitor DPI awareness for GUI probes."""
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return f"SetProcessDpiAwareness(2) hr={result}"
    except Exception as exc:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            return f"SetProcessDPIAware fallback (shcore failed: {exc})"
        except Exception as exc2:
            return f"dpi awareness failed: {exc}; fallback failed: {exc2}"


def resolve_window(
    title: Optional[str] = None,
    exe: Optional[str] = None,
    hwnd: Optional[int] = None,
    include_helpers: bool = False,
) -> Tuple[Optional[int], List[Dict[str, Any]]]:
    """Find a top-level window by hwnd/title/exe.

    Helper windows (terminals, Python, editors, Explorer) are excluded by
    default so a title search cannot accidentally match the spike's own
    command prompt.

    Returns (chosen_hwnd, all_matching_window_infos).
    """
    if hwnd:
        if not win32gui.IsWindow(hwnd):
            raise ValueError(f"Window handle does not exist: {hwnd}")
        return hwnd, [describe_window(hwnd)]

    if not title and not exe:
        raise ValueError("Provide at least one of --hwnd, --title, or --exe")

    candidates = list_windows(
        include_untitled=not title,
        include_invisible=False,
        title_filter=title,
        exe_filter=exe,
    )
    if not include_helpers:
        candidates = [info for info in candidates if not is_helper_window(info)]
    if not candidates:
        return None, []

    foreground = win32gui.GetForegroundWindow()
    for info in candidates:
        if info["hwnd"] == foreground:
            return foreground, candidates
    return candidates[0]["hwnd"], candidates


def resolve_app_window(
    app: str,
    include_helpers: bool = False,
) -> Tuple[Optional[int], List[Dict[str, Any]], Dict[str, str]]:
    """Resolve a target window using an app preset name."""
    preset = APP_PRESETS.get(app.lower())
    if preset is None:
        raise ValueError(f"Unknown app preset: {app}")
    hwnd, candidates = resolve_window(
        title=preset.get("title"),
        exe=preset.get("exe"),
        include_helpers=include_helpers,
    )
    return hwnd, candidates, preset


def list_testable_windows() -> List[Dict[str, Any]]:
    """Return visible non-helper windows with titles for user guidance."""
    return [
        info
        for info in list_windows(include_untitled=False, include_invisible=False)
        if not is_helper_window(info)
    ]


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
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32gui.SetForegroundWindow(hwnd)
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
    method: str = "auto",
    timeout: float = 0.8,
    maximize: bool = False,
) -> Dict[str, Any]:
    """Try to bring a top-level window to the foreground without toggling it off.

    Does not call SetForegroundWindow if the window is already foreground; this is
    deliberate, to avoid minimize/toggle behavior on repeat activations.
    """
    result: Dict[str, Any] = {
        "hwnd": hwnd,
        "method_requested": method,
        "success": False,
        "method_used": None,
        "attempts": [],
    }
    if not win32gui.IsWindow(hwnd):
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

    methods = (
        [method]
        if method != "auto"
        else ["setforeground", "alt", "attach", "topmost", "switch"]
    )
    for candidate in methods:
        try:
            _attempt_method(hwnd, candidate)
        except Exception as exc:
            result["attempts"].append(f"{candidate}:error:{exc}")
            continue
        if _wait_for_foreground(hwnd, timeout=0.35 if method == "auto" else timeout):
            result["attempts"].append(f"{candidate}:ok")
            result["success"] = True
            result["method_used"] = candidate
            if maximize and not win32gui.IsZoomed(hwnd):
                try:
                    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
                except Exception:
                    pass
            return result
        result["attempts"].append(f"{candidate}:failed")

    return result
