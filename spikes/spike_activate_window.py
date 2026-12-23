from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import win32con
import win32gui

import win32_spike_utils as spike_utils
from app.diagnostics import describe_window


def _print_candidates(candidates: List[Dict[str, Any]]) -> None:
    print(f"Matching windows ({len(candidates)}):")
    for info in candidates:
        print(
            f"  {'[FG]' if info.get('is_foreground') else '[  ]'} "
            f"hwnd={info.get('hwnd_hex')} pid={info.get('pid')} "
            f"exe={info.get('exe') or '?'} title={info.get('title')!r} "
            f"rect={tuple(info.get('rect') or ())} minimized={info.get('minimized')}"
        )


def print_no_target_help() -> None:
    print("No matching non-helper window found. Is the target app actually running?")
    print("Launch it first using your normal controller / curl endpoint, then rerun.")
    print("Example: curl -X POST http://127.0.0.1:8000/kodi")
    print("Then:    python spikes\\spike_activate_window.py --app kodi --iterations 5")
    testable = spike_utils.list_testable_windows()
    if testable:
        print("\nNon-helper windows currently open (use --hwnd if needed):")
        for info in testable[:30]:
            print(
                f"  hwnd={info.get('hwnd_hex')} pid={info.get('pid')} "
                f"exe={info.get('exe') or '?'} title={info.get('title')!r} "
                f"minimized={info.get('minimized')}"
            )
    else:
        print("\n(No non-helper windows with titles are currently visible.)")


def _ensure_target_foreground(hwnd: int, settle: float) -> bool:
    result = spike_utils.activate_window(hwnd, method="auto")
    time.sleep(settle)
    return bool(result.get("success")) and win32gui.GetForegroundWindow() == hwnd


def _spawn_distractor() -> subprocess.Popen:
    script = Path(__file__).with_name("spike_distractor.py")
    return subprocess.Popen([sys.executable, str(script)])


def _find_distractor_hwnd(timeout: float = 3.0) -> Optional[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # The distractor runs under python.exe, which is normally excluded as a
        # helper executable, so explicitly include helpers for this lookup.
        hwnd, _ = spike_utils.resolve_window(
            title="HTPC Activation Spike Distractor",
            include_helpers=True,
        )
        if hwnd:
            return hwnd
        time.sleep(0.1)
    return None


def _bring_distractor_foreground(hwnd: int, settle: float) -> bool:
    result = spike_utils.activate_window(hwnd, method="auto")
    time.sleep(settle)
    return bool(result.get("success")) and win32gui.GetForegroundWindow() == hwnd


def run_scenario(
    hwnd: int,
    scenario: str,
    method: str,
    settle: float,
    distractor_hwnd: Optional[int],
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "scenario": scenario,
        "method_requested": method,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

    # Put target in foreground before applying the scenario's disruption.
    setup_ok = _ensure_target_foreground(hwnd, settle)
    record["setup_ok"] = setup_ok
    if not setup_ok:
        record.update({"success": False, "error": "could not put target foreground for setup"})
        return record

    rect_before = list(win32gui.GetWindowRect(hwnd))
    record["rect_before"] = rect_before
    record["foreground_before"] = win32gui.GetForegroundWindow()

    if scenario == "foreground":
        # Call activation while target is already foreground. It must not toggle/minimize.
        pass
    elif scenario == "minimized":
        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        time.sleep(settle)
        record["was_minimized_before_activate"] = bool(win32gui.IsIconic(hwnd))
        record["foreground_before"] = win32gui.GetForegroundWindow()
    elif scenario == "behind":
        if distractor_hwnd is None:
            record.update({"success": False, "error": "distractor window unavailable"})
            return record
        distractor_ok = _bring_distractor_foreground(distractor_hwnd, settle)
        record["distractor_foreground_ok"] = distractor_ok
        record["foreground_before"] = win32gui.GetForegroundWindow()
        record["setup_foreground_ok"] = distractor_ok and record["foreground_before"] != hwnd
        if not record["setup_foreground_ok"]:
            record.update({"success": False, "error": "could not put target behind distractor"})
            return record
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    started = time.monotonic()
    try:
        activation = spike_utils.activate_window(hwnd, method=method)
    except Exception as exc:
        record.update({"success": False, "error": f"activation exception: {exc}"})
        return record
    elapsed = time.monotonic() - started

    time.sleep(settle)
    foreground_after = win32gui.GetForegroundWindow()
    rect_after = list(win32gui.GetWindowRect(hwnd))
    minimized_after = bool(win32gui.IsIconic(hwnd))
    success = bool(
        activation.get("success")
        and foreground_after == hwnd
        and not minimized_after
    )

    record.update(
        {
            "success": success,
            "elapsed_ms": round(elapsed * 1000, 1),
            "activation": activation,
            "foreground_after": foreground_after,
            "foreground_after_title": win32gui.GetWindowText(foreground_after),
            "rect_after": rect_after,
            "rect_changed": rect_after != rect_before,
            "minimized_after": minimized_after,
        }
    )
    return record


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Stage 1 spike: test Win32 activation against already-foreground, "
            "minimized, and behind-another-window scenarios."
        )
    )
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="Target top-level window handle")
    parser.add_argument("--title", help="Target window title substring (case-insensitive)")
    parser.add_argument("--exe", help="Target executable name substring (case-insensitive)")
    parser.add_argument(
        "--app",
        choices=sorted(spike_utils.APP_PRESETS),
        help="Preset target (recommended): kodi, netflix, sportsnet, rogers, edge",
    )
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument(
        "--scenario",
        choices=["all", "foreground", "minimized", "behind"],
        default="all",
    )
    parser.add_argument(
        "--method",
        choices=["auto", "setforeground", "alt", "attach", "topmost", "switch"],
        default="auto",
        help="Activation method to test (auto tries fallbacks in order)",
    )
    parser.add_argument("--settle", type=float, default=0.35, help="Seconds to wait after state changes")
    parser.add_argument("--json-output", help="Write detailed results JSON to this path")
    args = parser.parse_args()

    print("DPI awareness:", spike_utils.enable_dpi_awareness())

    title = args.title
    exe = args.exe
    if args.app:
        preset = spike_utils.APP_PRESETS[args.app]
        title = preset.get("title")
        exe = preset.get("exe")

    try:
        hwnd, candidates = spike_utils.resolve_window(
            title=title, exe=exe, hwnd=args.hwnd
        )
    except Exception as exc:
        print(f"Could not resolve target window: {exc}")
        return 2

    if not hwnd:
        print_no_target_help()
        return 2

    _print_candidates(candidates)
    target_info = describe_window(hwnd)
    print("Selected target:", json.dumps(target_info, default=str, indent=2))

    scenarios = (
        ["foreground", "minimized", "behind"]
        if args.scenario == "all"
        else [args.scenario]
    )

    distractor_proc: Optional[subprocess.Popen] = None
    distractor_hwnd: Optional[int] = None
    if "behind" in scenarios:
        distractor_proc = _spawn_distractor()
        distractor_hwnd = _find_distractor_hwnd()
        if not distractor_hwnd:
            print("Warning: could not find distractor window; 'behind' scenario will fail.")

    results: List[Dict[str, Any]] = []
    try:
        for iteration in range(1, args.iterations + 1):
            for scenario in scenarios:
                record = run_scenario(
                    hwnd,
                    scenario,
                    args.method,
                    args.settle,
                    distractor_hwnd,
                )
                record["iteration"] = iteration
                results.append(record)
                status = "PASS" if record.get("success") else "FAIL"
                used = (record.get("activation") or {}).get("method_used")
                print(
                    f"iter={iteration} scenario={scenario} method={args.method} "
                    f"-> {status} used={used} elapsed={record.get('elapsed_ms')}ms "
                    f"rect_changed={record.get('rect_changed')} "
                    f"attempts={(record.get('activation') or {}).get('attempts')}"
                )
                if not record.get("success"):
                    print("   detail:", json.dumps(record, default=str))
    finally:
        if distractor_proc is not None:
            distractor_proc.terminate()
            try:
                distractor_proc.wait(timeout=2)
            except Exception:
                distractor_proc.kill()

    summary: Dict[str, Dict[str, Any]] = {}
    for scenario in scenarios:
        subset = [r for r in results if r.get("scenario") == scenario]
        passed = sum(1 for r in subset if r.get("success"))
        method_counts: Dict[str, int] = {}
        rect_changed = sum(1 for r in subset if r.get("rect_changed"))
        for r in subset:
            used = (r.get("activation") or {}).get("method_used") or "none"
            method_counts[used] = method_counts.get(used, 0) + 1
        summary[scenario] = {
            "passed": passed,
            "attempts": len(subset),
            "method_used_counts": method_counts,
            "rect_changed_count": rect_changed,
        }

    print("\n=== Summary ===")
    print(json.dumps(summary, indent=2))

    if args.json_output:
        output = {
            "target": target_info,
            "method": args.method,
            "scenarios": scenarios,
            "iterations": args.iterations,
            "results": results,
            "summary": summary,
        }
        Path(args.json_output).write_text(
            json.dumps(output, indent=2, default=str), encoding="utf-8"
        )
        print(f"Wrote {args.json_output}")

    failures = sum(1 for r in results if not r.get("success"))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
