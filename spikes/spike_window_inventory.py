from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.diagnostics import (
    get_cdp_status,
    get_foreground_window_info,
    get_process_list,
    list_windows,
)


def build_snapshot(args: argparse.Namespace) -> Dict[str, Any]:
    return {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "foreground": get_foreground_window_info(),
        "windows": list_windows(
            include_untitled=args.include_untitled,
            include_invisible=args.include_invisible,
            include_children=args.include_children,
            title_filter=args.title,
            exe_filter=args.exe,
        ),
        "target_processes": get_process_list(),
        "cdp": get_cdp_status(port=args.cdp_port),
    }


def _window_line(info: Dict[str, Any]) -> str:
    marker = "[FG]" if info.get("is_foreground") else "[  ]"
    return (
        f"{marker} hwnd={info.get('hwnd_hex')} pid={info.get('pid')} "
        f"exe={info.get('exe') or '?'} class={info.get('class_name')!r} "
        f"title={info.get('title')!r} rect={tuple(info.get('rect') or ())} "
        f"visible={info.get('visible')} minimized={info.get('minimized')}"
    )


def print_snapshot(snapshot: Dict[str, Any], args: argparse.Namespace) -> None:
    if args.json:
        print(json.dumps(snapshot, indent=2, default=str))
        return

    print(f"\n=== Snapshot {snapshot['timestamp']} ===")
    fg = snapshot.get("foreground")
    print("Foreground:")
    print(f"  {_window_line(fg)}" if fg else "  none")

    windows = snapshot.get("windows", [])
    print(f"\nWindows ({len(windows)}):")
    for info in windows:
        print(f"  {_window_line(info)}")
        for child in info.get("children", []):
            print(
                f"      child hwnd={child.get('hwnd_hex')} pid={child.get('pid')} "
                f"exe={child.get('exe') or '?'} class={child.get('class_name')!r} "
                f"title={child.get('title')!r} rect={tuple(child.get('rect') or ())} "
                f"visible={child.get('visible')}"
            )

    processes = snapshot.get("target_processes", [])
    print(f"\nTarget processes ({len(processes)}):")
    for proc in processes:
        print(f"  pid={proc.get('pid')} image={proc.get('image')}")
    if not processes:
        print("  none")

    cdp = snapshot.get("cdp", {})
    print(f"\nCDP: ok={cdp.get('ok')} url={cdp.get('url')}")
    if cdp.get("ok"):
        info = cdp.get("info", {})
        print(f"  Browser={info.get('Browser')!r}")
        print(f"  webSocketDebuggerUrl={info.get('webSocketDebuggerUrl')!r}")
    elif cdp.get("error"):
        print(f"  error={cdp.get('error')}")


def _process_key(proc: Dict[str, str]):
    return (proc.get("image", ""), proc.get("pid", ""))


def watch(args: argparse.Namespace) -> None:
    start = time.monotonic()
    deadline = start + args.watch
    prev = build_snapshot(args)
    print_snapshot(prev, args)

    prev_fg = (prev.get("foreground") or {}).get("hwnd")
    prev_windows = {w["hwnd"]: w for w in prev.get("windows", [])}
    prev_processes = {_process_key(p) for p in prev.get("target_processes", [])}
    prev_cdp_ok = prev.get("cdp", {}).get("ok")

    while time.monotonic() < deadline:
        time.sleep(max(0.05, args.interval))
        current = build_snapshot(args)
        elapsed = time.monotonic() - start

        def emit(message: str, data: Dict[str, Any] | None = None) -> None:
            if args.json:
                print(json.dumps({"t": round(elapsed, 1), "event": message, "data": data}, default=str))
            else:
                print(f"[+{elapsed:5.1f}s] {message}")
                if data is not None:
                    print(f"    {data}")

        current_fg = (current.get("foreground") or {}).get("hwnd")
        if current_fg != prev_fg:
            emit("FOREGROUND", _window_line(current.get("foreground") or {}))
            prev_fg = current_fg

        current_windows = {w["hwnd"]: w for w in current.get("windows", [])}
        for hwnd, info in current_windows.items():
            if hwnd not in prev_windows:
                emit("WINDOW APPEARED", _window_line(info))
            else:
                old = prev_windows[hwnd]
                changed = {
                    key: (old.get(key), info.get(key))
                    for key in ("title", "rect", "minimized", "visible", "exe", "class_name")
                    if old.get(key) != info.get(key)
                }
                if changed:
                    emit("WINDOW CHANGED", f"{_window_line(info)} changes={changed}")
        for hwnd, info in prev_windows.items():
            if hwnd not in current_windows:
                emit("WINDOW GONE", f"hwnd={info.get('hwnd_hex')} title={info.get('title')!r} exe={info.get('exe')}")
        prev_windows = current_windows

        current_processes = {_process_key(p) for p in current.get("target_processes", [])}
        for item in sorted(current_processes - prev_processes):
            emit("PROCESS STARTED", f"pid={item[1]} image={item[0]}")
        for item in sorted(prev_processes - current_processes):
            emit("PROCESS EXITED", f"pid={item[1]} image={item[0]}")
        prev_processes = current_processes

        cdp = current.get("cdp", {})
        cdp_ok = cdp.get("ok")
        if cdp_ok != prev_cdp_ok:
            emit("CDP STATUS", f"ok={cdp_ok} info={cdp.get('info') or cdp.get('error')}")
            prev_cdp_ok = cdp_ok

    print("\n=== Watch complete ===")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 1 spike: inspect visible windows/processes/CDP on Windows."
    )
    parser.add_argument("--watch", type=float, default=0.0, help="Watch for this many seconds")
    parser.add_argument("--interval", type=float, default=0.5, help="Watch polling interval seconds")
    parser.add_argument("--title", help="Only include windows whose title contains this text (case-insensitive)")
    parser.add_argument("--exe", help="Only include windows whose exe contains this text (case-insensitive)")
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="Not used for inventory; present for symmetry")
    parser.add_argument("--include-untitled", action="store_true", help="Include windows with empty titles")
    parser.add_argument("--include-invisible", action="store_true", help="Include invisible top-level windows")
    parser.add_argument("--include-children", action="store_true", help="Include child windows in snapshot output")
    parser.add_argument("--cdp-port", type=int, default=9222, help="Edge remote debugging port")
    parser.add_argument("--json", action="store_true", help="Emit JSON (snapshot or line-delimited watch events)")
    args = parser.parse_args()

    if args.watch > 0:
        watch(args)
    else:
        print_snapshot(build_snapshot(args), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
