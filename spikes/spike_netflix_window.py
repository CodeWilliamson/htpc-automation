from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import win32con
import win32gui

from app.diagnostics import get_foreground_window_info, get_process_list, list_windows
import win32_spike_utils

NETFLIX_APP_ID = "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App"


def launch_netflix() -> int:
    completed = subprocess.run(
        ["explorer.exe", f"shell:appsFolder\\{NETFLIX_APP_ID}"],
        check=False,
    )
    return completed.returncode


def find_netflix_windows() -> List[Dict[str, Any]]:
    all_windows = list_windows(
        include_untitled=True,
        include_invisible=False,
        include_children=False,
    )
    matches = []
    for info in all_windows:
        if win32_spike_utils.is_helper_window(info):
            continue
        title = (info.get("title") or "").lower()
        exe = (info.get("exe") or "").lower()
        if "netflix" in title or "netflix" in exe:
            # Re-describe with children to inspect the app window tree.
            from app.diagnostics import describe_window

            detailed = describe_window(info["hwnd"], include_children=True)
            detailed["is_foreground"] = info.get("is_foreground", False)
            matches.append(detailed)
    return matches


def print_matches(matches: List[Dict[str, Any]]) -> None:
    for info in matches:
        print(
            f"TOP hwnd={info.get('hwnd_hex')} pid={info.get('pid')} "
            f"exe={info.get('exe')} class={info.get('class_name')!r} "
            f"title={info.get('title')!r} rect={tuple(info.get('rect') or ())} "
            f"visible={info.get('visible')} minimized={info.get('minimized')} "
            f"foreground={info.get('is_foreground')}"
        )
        for child in info.get("children", []):
            print(
                f"  CHILD hwnd={child.get('hwnd_hex')} pid={child.get('pid')} "
                f"exe={child.get('exe')} class={child.get('class_name')!r} "
                f"title={child.get('title')!r} rect={tuple(child.get('rect') or ())} "
                f"visible={child.get('visible')}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Stage 1 spike S1.4: inspect the Netflix UWP window/process/child-window tree."
    )
    parser.add_argument("--launch", action="store_true", help="Launch Netflix app before inspecting")
    parser.add_argument("--timeout", type=float, default=15.0, help="Seconds to wait for Netflix window")
    parser.add_argument("--close-test", action="store_true", help="Send WM_CLOSE to first Netflix window and report result")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")
    args = parser.parse_args()

    if args.launch:
        rc = launch_netflix()
        print(
            f"explorer launch returncode={rc} "
            "(explorer.exe often returns nonzero even when the app launch succeeds; "
            "the window check below is authoritative)"
        )

    deadline = time.monotonic() + args.timeout
    matches: List[Dict[str, Any]] = []
    while time.monotonic() < deadline:
        matches = find_netflix_windows()
        if matches:
            break
        time.sleep(0.5)

    if not matches:
        print("No Netflix window found within timeout.")
        print("Foreground:", get_foreground_window_info())
        print("Visible windows sample:")
        visible = list_windows(include_untitled=False, include_invisible=False)[:20]
        for info in visible:
            print(
                f"  hwnd={info.get('hwnd_hex')} pid={info.get('pid')} "
                f"exe={info.get('exe')} class={info.get('class_name')!r} "
                f"title={info.get('title')!r}"
            )
        return 2

    # Give the app a moment to finish creating its child windows.
    time.sleep(1.0)
    matches = find_netflix_windows()
    processes = get_process_list(["msedge.exe", "netflix.exe", "applicationframehost.exe"])

    payload: Dict[str, Any] = {
        "foreground": get_foreground_window_info(),
        "netflix_windows": matches,
        "processes": processes,
    }

    if args.json:
        print(json.dumps(payload, indent=2, default=str))
    else:
        print("Foreground:")
        print(" ", get_foreground_window_info())
        print("\nNetflix matching windows and children:")
        print_matches(matches)
        print("\nRelevant processes (Edge / Netflix / ApplicationFrameHost):")
        for proc in processes:
            print(f"  pid={proc.get('pid')} image={proc.get('image')}")

    if args.close_test:
        target_hwnd = matches[0]["hwnd"]
        print(f"\nSending WM_CLOSE to hwnd={hex(target_hwnd)} title={matches[0].get('title')!r} ...")
        win32gui.PostMessage(target_hwnd, win32con.WM_CLOSE, 0, 0)
        time.sleep(3.0)
        still_exists = bool(win32gui.IsWindow(target_hwnd))
        remaining_matches = find_netflix_windows()
        remaining_processes = get_process_list(["msedge.exe", "netflix.exe", "applicationframehost.exe"])
        print(f"Window still exists after WM_CLOSE: {still_exists}")
        print(f"Netflix matches remaining: {len(remaining_matches)}")
        print("Remaining processes:")
        for proc in remaining_processes:
            print(f"  pid={proc.get('pid')} image={proc.get('image')}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
