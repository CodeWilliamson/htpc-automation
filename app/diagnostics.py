from __future__ import annotations

import ctypes
import csv
import io
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterable, List, Optional

import win32api
import win32con
import win32gui
import win32process

DEFAULT_CDP_PORT = 9222
DEFAULT_TARGET_PROCESSES = (
    "msedge.exe",
    "kodi.exe",
    "netflix.exe",
    "applicationframehost.exe",
)

# --- ctypes helpers for process executable names -------------------------

_kernel32 = ctypes.windll.kernel32
_kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
_kernel32.OpenProcess.restype = ctypes.c_void_p
_kernel32.QueryFullProcessImageNameW.argtypes = [
    ctypes.c_void_p,
    ctypes.c_ulong,
    ctypes.c_wchar_p,
    ctypes.POINTER(ctypes.c_ulong),
]
_kernel32.QueryFullProcessImageNameW.restype = ctypes.c_int
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
_kernel32.CloseHandle.restype = ctypes.c_int

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _process_exe_from_pid(pid: int) -> str:
    if pid <= 0:
        return ""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.basename(buffer.value)
    finally:
        _kernel32.CloseHandle(handle)
    return ""


def _tasklist_rows() -> List[Dict[str, str]]:
    """Return tasklist rows as dicts (Image Name, PID, ...)."""
    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return []

    rows: List[Dict[str, str]] = []
    if not completed.stdout:
        return rows
    reader = csv.reader(io.StringIO(completed.stdout))
    for row in reader:
        if len(row) >= 2:
            rows.append({"image": row[0], "pid": row[1]})
    return rows


def _tasklist_pid_map() -> Dict[int, str]:
    result: Dict[int, str] = {}
    for row in _tasklist_rows():
        try:
            result[int(row["pid"])] = row["image"]
        except (ValueError, KeyError):
            continue
    return result


def get_process_list(target_names: Optional[Iterable[str]] = None) -> List[Dict[str, str]]:
    """List running processes, optionally filtered by executable name."""
    wanted = {name.lower() for name in (target_names or DEFAULT_TARGET_PROCESSES)}
    matches: List[Dict[str, str]] = []
    for row in _tasklist_rows():
        image = row.get("image", "")
        if not wanted or image.lower() in wanted:
            matches.append({"image": image, "pid": row.get("pid", "")})
    matches.sort(key=lambda item: (item["image"].lower(), item["pid"]))
    return matches


def _monitor_info(hwnd: int) -> Optional[Dict[str, Any]]:
    try:
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        info = win32api.GetMonitorInfo(monitor)
        return {
            "monitor": list(info.get("Monitor", ())),
            "work": list(info.get("Work", ())),
            "device": info.get("Device", ""),
            "primary": bool(info.get("Flags", 0) & 1),
        }
    except Exception:
        return None


def describe_window(
    hwnd: int,
    pid_map: Optional[Dict[int, str]] = None,
    include_children: bool = False,
) -> Dict[str, Any]:
    """Return diagnostic details for a Win32 window handle."""
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Exception:
        pid = 0

    exe = _process_exe_from_pid(pid)
    if not exe and pid_map:
        exe = pid_map.get(pid, "")

    try:
        rect = list(win32gui.GetWindowRect(hwnd))
    except Exception:
        rect = []

    try:
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        title = ""

    try:
        class_name = win32gui.GetClassName(hwnd)
    except Exception:
        class_name = ""

    try:
        visible = bool(win32gui.IsWindowVisible(hwnd))
    except Exception:
        visible = False

    try:
        minimized = bool(win32gui.IsIconic(hwnd))
    except Exception:
        minimized = False

    info: Dict[str, Any] = {
        "hwnd": int(hwnd),
        "hwnd_hex": hex(int(hwnd)),
        "title": title,
        "class_name": class_name,
        "pid": int(pid),
        "exe": exe,
        "rect": rect,
        "width": (rect[2] - rect[0]) if len(rect) == 4 else None,
        "height": (rect[3] - rect[1]) if len(rect) == 4 else None,
        "visible": visible,
        "minimized": minimized,
        "is_foreground": win32gui.GetForegroundWindow() == hwnd,
    }
    monitor = _monitor_info(hwnd)
    if monitor:
        info["monitor"] = monitor

    if include_children:
        child_hwnds: List[int] = []

        def _collect_child(child_hwnd: int, _extra: Any) -> bool:
            child_hwnds.append(child_hwnd)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, _collect_child, None)
        except Exception:
            child_hwnds = []
        info["children"] = [
            describe_window(child_hwnd, pid_map=pid_map, include_children=False)
            for child_hwnd in child_hwnds
        ]

    return info


def list_windows(
    include_untitled: bool = False,
    include_invisible: bool = False,
    include_children: bool = False,
    title_filter: Optional[str] = None,
    exe_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Enumerate top-level windows with diagnostic metadata.

    Enumeration preserves Windows Z-order (top/foreground-most first).
    """
    hwnds: List[int] = []
    foreground = win32gui.GetForegroundWindow()

    def _enum_callback(hwnd: int, _extra: Any) -> bool:
        hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(_enum_callback, None)
    pid_map = _tasklist_pid_map()

    title_needle = title_filter.lower() if title_filter else None
    exe_needle = exe_filter.lower() if exe_filter else None

    results: List[Dict[str, Any]] = []
    for hwnd in hwnds:
        visible = bool(win32gui.IsWindowVisible(hwnd))
        if not include_invisible and not visible:
            continue
        try:
            title = win32gui.GetWindowText(hwnd)
        except Exception:
            title = ""
        if not include_untitled and not title:
            continue
        if title_needle and title_needle not in title.lower():
            continue
        info = describe_window(hwnd, pid_map=pid_map, include_children=include_children)
        if exe_needle and exe_needle not in info.get("exe", "").lower():
            continue
        info["is_foreground"] = hwnd == foreground
        results.append(info)
    return results


def get_foreground_window_info() -> Optional[Dict[str, Any]]:
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return None
    info = describe_window(hwnd, pid_map=_tasklist_pid_map())
    info["is_foreground"] = True
    return info


def get_cdp_status(port: Optional[int] = None) -> Dict[str, Any]:
    if port is None:
        try:
            from app.edge import get_cdp_port

            port = get_cdp_port()
        except Exception:
            port = DEFAULT_CDP_PORT
    url = f"http://127.0.0.1:{port}/json/version"
    result: Dict[str, Any] = {"url": url, "port": port, "ok": False}
    try:
        with urllib.request.urlopen(url, timeout=1.5) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
        result["ok"] = True
        result["info"] = {
            "Browser": payload.get("Browser"),
            "Protocol-Version": payload.get("Protocol-Version"),
            "User-Agent": payload.get("User-Agent"),
            "webSocketDebuggerUrl": payload.get("webSocketDebuggerUrl"),
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result["error"] = str(exc)
    except Exception as exc:
        result["error"] = str(exc)
    return result


def get_diagnostics(
    include_windows: bool = True,
    include_processes: bool = True,
    include_cdp: bool = True,
) -> Dict[str, Any]:
    """Collect a JSON-serializable snapshot for debugging."""
    data: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    try:
        data["foreground"] = get_foreground_window_info()
    except Exception as exc:
        data["foreground_error"] = str(exc)

    if include_windows:
        try:
            data["windows"] = list_windows()
        except Exception as exc:
            data["windows_error"] = str(exc)

    if include_processes:
        try:
            data["target_processes"] = get_process_list()
        except Exception as exc:
            data["processes_error"] = str(exc)

    if include_cdp:
        try:
            data["cdp"] = get_cdp_status()
        except Exception as exc:
            data["cdp_error"] = str(exc)

    return data
