from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.diagnostics import get_foreground_window_info, list_windows


def _get_awareness() -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    try:
        value = ctypes.c_int()
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        handle = kernel32.GetCurrentProcess()
        get_awareness = ctypes.windll.shcore.GetProcessDpiAwareness
        get_awareness.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        get_awareness.restype = ctypes.c_long
        hr = get_awareness(handle, ctypes.byref(value))
        labels = {0: "unaware", 1: "system", 2: "per-monitor"}
        result["hr"] = hr
        result["value"] = value.value
        result["label"] = labels.get(value.value, f"unknown({value.value})")
    except Exception as exc:
        result["error"] = str(exc)
    return result


def _apply_mode(mode: str) -> Dict[str, Any]:
    applied: Dict[str, Any] = {"requested_mode": mode}
    if mode == "current":
        applied["action"] = "none"
        return applied
    if mode == "aware":
        try:
            hr = ctypes.windll.shcore.SetProcessDpiAwareness(2)
            applied["action"] = f"SetProcessDpiAwareness(2) hr={hr}"
        except Exception as exc:
            applied["shcore_error"] = str(exc)
            try:
                ctypes.windll.user32.SetProcessDPIAware()
                applied["action"] = "SetProcessDPIAware()"
            except Exception as exc2:
                applied["fallback_error"] = str(exc2)
        return applied
    if mode == "unaware":
        try:
            hr = ctypes.windll.shcore.SetProcessDpiAwareness(0)
            applied["action"] = f"SetProcessDpiAwareness(0) hr={hr}"
        except Exception as exc:
            applied["error"] = str(exc)
        return applied
    raise ValueError(f"Unknown mode: {mode}")


def _safe_call(func):
    try:
        return func()
    except Exception as exc:
        return f"error: {exc}"


def collect_metrics(mode: str, window_title: str | None) -> Dict[str, Any]:
    applied = _apply_mode(mode)
    awareness = _get_awareness()

    # Import after setting awareness so PyAutoGUI/Pillow observe the intended mode.
    import pyautogui

    user32 = ctypes.windll.user32
    user32.GetDpiForSystem.restype = ctypes.c_uint
    user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
    user32.GetDpiForWindow.restype = ctypes.c_uint
    metrics: Dict[str, Any] = {
        "applied": applied,
        "awareness": awareness,
        "pyautogui_size": list(pyautogui.size()),
        "pyautogui_position": list(pyautogui.position()),
        "screenshot_size": None,
        "win32_primary": {
            "cx": _safe_call(lambda: user32.GetSystemMetrics(0)),
            "cy": _safe_call(lambda: user32.GetSystemMetrics(1)),
        },
        "win32_virtual": {
            "x": _safe_call(lambda: user32.GetSystemMetrics(76)),
            "y": _safe_call(lambda: user32.GetSystemMetrics(77)),
            "cx": _safe_call(lambda: user32.GetSystemMetrics(78)),
            "cy": _safe_call(lambda: user32.GetSystemMetrics(79)),
        },
        "dpi_for_system": _safe_call(lambda: user32.GetDpiForSystem()),
        "foreground": get_foreground_window_info(),
    }

    def take_screenshot():
        image = pyautogui.screenshot()
        size = list(image.size)
        image.close()
        return size

    metrics["screenshot_size"] = _safe_call(take_screenshot)

    target_info = None
    if window_title:
        matches = list_windows(title_filter=window_title)
        if matches:
            target_info = matches[0]
            hwnd = target_info["hwnd"]
            metrics["window_dpi"] = _safe_call(lambda: user32.GetDpiForWindow(ctypes.c_void_p(hwnd)))
    metrics["window"] = target_info
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 1 spike: compare Win32/PyAutoGUI coordinates with/without DPI awareness."
    )
    parser.add_argument(
        "--mode",
        choices=["current", "aware", "unaware"],
        default="aware",
        help="DPI awareness setting to request in this process",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Spawn child processes for current/aware/unaware and print each result",
    )
    parser.add_argument("--window-title", help="Optional window title substring to inspect window DPI/rect")
    args = parser.parse_args()

    if args.compare:
        for mode in ("current", "aware", "unaware"):
            cmd = [sys.executable, str(Path(__file__).resolve()), "--mode", mode]
            if args.window_title:
                cmd.extend(["--window-title", args.window_title])
            completed = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            print(f"\n=== DPI mode: {mode} (exit={completed.returncode}) ===")
            if completed.stdout.strip():
                print(completed.stdout.strip())
            if completed.stderr.strip():
                print("stderr:", completed.stderr.strip())
        return 0

    metrics = collect_metrics(args.mode, args.window_title)
    print(json.dumps(metrics, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
