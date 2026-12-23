from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import win32gui

import win32_spike_utils as spike_utils
import spike_activate_window as activation
from app.diagnostics import (
    get_cdp_status,
    get_foreground_window_info,
    get_process_list,
    list_windows,
)

KODI_EXE = Path(r"C:\Program Files\Kodi\kodi.exe")
NETFLIX_APP_ID = "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App"


def classify_app_window(info: Dict[str, Any]) -> Optional[str]:
    if spike_utils.is_helper_window(info):
        return None
    exe = (info.get("exe") or "").lower()
    title = (info.get("title") or "").lower()

    if exe == "kodi.exe" or "kodi" in exe:
        return "kodi"
    if exe == "msedge.exe":
        if "netflix" in title:
            return "netflix"
        if "sportsnet" in title:
            return "sportsnet"
        if "rogers" in title or "xfinity" in title:
            return "rogers"
        return "msedge-other"
    return None


def snapshot_for_report() -> Dict[str, Any]:
    return {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "foreground": get_foreground_window_info(),
        "windows": list_windows(include_untitled=False, include_invisible=False),
        "target_processes": get_process_list(),
        "cdp": get_cdp_status(),
    }


def detect_targets() -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    known: List[Dict[str, Any]] = []
    unclassified: List[Dict[str, Any]] = []
    seen = set()
    for info in list_windows(include_untitled=False, include_invisible=False):
        app = classify_app_window(info)
        if app is None:
            continue
        hwnd = info["hwnd"]
        if hwnd in seen:
            continue
        seen.add(hwnd)
        entry = {"app": app, "hwnd": hwnd, "info": info}
        if app == "msedge-other":
            unclassified.append(entry)
        else:
            known.append(entry)
    return known, unclassified


def collect_dpi_modes() -> Dict[str, Any]:
    dpi_script = Path(__file__).with_name("spike_dpi.py")
    results: Dict[str, Any] = {}
    for mode in ("current", "aware", "unaware"):
        try:
            completed = subprocess.run(
                [sys.executable, str(dpi_script), "--mode", mode],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if completed.returncode == 0:
                results[mode] = json.loads(completed.stdout)
            else:
                results[mode] = {
                    "error": (completed.stderr or completed.stdout or "").strip(),
                    "returncode": completed.returncode,
                }
        except Exception as exc:
            results[mode] = {"error": str(exc)}
    return results


def launch_app(app: str, timeout: float = 25.0) -> bool:
    if app == "kodi":
        if not KODI_EXE.exists():
            print(f"Kodi executable not found: {KODI_EXE}")
            return False
        subprocess.Popen([str(KODI_EXE)])
    elif app == "netflix":
        completed = subprocess.run(
            ["explorer.exe", f"shell:appsFolder\\{NETFLIX_APP_ID}"],
            check=False,
        )
        print(
            f"explorer.exe returncode={completed.returncode} "
            "(nonzero can still mean launch succeeded; waiting for window)"
        )
    elif app in ("sportsnet", "rogers"):
        url = f"http://127.0.0.1:8000/{app}"
        print(f"Calling server endpoint POST {url} ...")
        try:
            request = urllib.request.Request(url, method="POST")
            with urllib.request.urlopen(request, timeout=90) as response:
                body = response.read().decode("utf-8", errors="replace")
                print(f"Server response status={response.status}: {body[:500]}")
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
            print(
                f"Server endpoint returned HTTP {exc.code} (window may still have opened; "
                f"checking for it): {body[:500]}"
            )
        except Exception as exc:
            print(
                f"Server launch call failed: {exc}\n"
                "The window may still have opened; will still check for it."
            )
    else:
        return False

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        known, _ = detect_targets()
        if any(entry["app"] == app for entry in known):
            return True
        time.sleep(0.5)
    return False


def summarize_results(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {}
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for record in results:
        key = f"{record.get('app')}:{record.get('scenario')}"
        groups.setdefault(key, []).append(record)
    for key, subset in groups.items():
        passed = sum(1 for record in subset if record.get("success"))
        methods: Dict[str, int] = {}
        rect_changed = sum(1 for record in subset if record.get("rect_changed"))
        for record in subset:
            used = (record.get("activation") or {}).get("method_used") or "none"
            methods[used] = methods.get(used, 0) + 1
        summary[key] = {
            "passed": passed,
            "attempts": len(subset),
            "method_used_counts": methods,
            "rect_changed_count": rect_changed,
        }
    return summary


def write_markdown(path: Path, report: Dict[str, Any]) -> None:
    lines: List[str] = []
    lines.append("# Stage 1 Spike Report")
    lines.append("")
    lines.append(f"Generated: {report['timestamp']}")
    lines.append("")
    lines.append("## DPI Modes")
    lines.append("")
    lines.append(
        "| Mode | Awareness | PyAutoGUI size | Screenshot size | Win32 primary | DPI system |"
    )
    lines.append("|---|---|---|---|---|---|")
    for mode in ("current", "aware", "unaware"):
        data = report.get("dpi_modes", {}).get(mode, {})
        if "error" in data:
            lines.append(f"| {mode} | error: {data['error']} | | | | |")
            continue
        awareness = (data.get("awareness") or {}).get("label")
        lines.append(
            f"| {mode} | {awareness} | {data.get('pyautogui_size')} | "
            f"{data.get('screenshot_size')} | {data.get('win32_primary')} | "
            f"{data.get('dpi_for_system')} |"
        )
    lines.append("")
    lines.append("## Detected App Windows")
    lines.append("")
    lines.append("| App | hwnd | exe | title | rect | minimized |")
    lines.append("|---|---|---|---|---|---|")
    for entry in report.get("targets_tested", []):
        info = entry["info"]
        lines.append(
            f"| {entry.get('app')} | {info.get('hwnd_hex')} | {info.get('exe')} | "
            f"{info.get('title')} | {info.get('rect')} | {info.get('minimized')} |"
        )
    if not report.get("targets_tested"):
        lines.append("| (none) | | | | | |")
    unclassified = report.get("unclassified_windows", [])
    if unclassified:
        lines.append("")
        lines.append("### Unclassified msedge.exe windows")
        for entry in unclassified:
            info = entry["info"]
            lines.append(
                f"- hwnd={info.get('hwnd_hex')} title={info.get('title')!r} "
                f"rect={info.get('rect')} minimized={info.get('minimized')}"
            )
    lines.append("")
    lines.append("## Activation Summary")
    lines.append("")
    lines.append("| App | Scenario | Passed | Attempts | Methods used | rect_changed |")
    lines.append("|---|---|---:|---:|---|---:|")
    for key, value in sorted(report.get("activation_summary", {}).items()):
        app, scenario = key.split(":", 1)
        lines.append(
            f"| {app} | {scenario} | {value.get('passed')} | {value.get('attempts')} | "
            f"{value.get('method_used_counts')} | {value.get('rect_changed_count')} |"
        )
    if not report.get("activation_summary"):
        lines.append("| (none) | | | | | |")
    lines.append("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Guided Stage 1 spike: collects DPI/window diagnostics and tests "
            "window activation on currently open target apps."
        )
    )
    parser.add_argument(
        "--app",
        choices=["all", "kodi", "netflix", "sportsnet", "rogers", "msedge-other"],
        default="all",
        help="Limit activation testing to one detected target app",
    )
    parser.add_argument(
        "--launch",
        choices=["kodi", "netflix", "sportsnet", "rogers"],
        help="Launch this app before detecting/testing (Edge apps call the local server endpoint)",
    )
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument(
        "--scenario",
        choices=["all", "foreground", "minimized", "behind"],
        default="all",
    )
    parser.add_argument(
        "--method",
        choices=["auto", "setforeground", "alt", "attach", "topmost", "switch"],
        default="auto",
    )
    parser.add_argument("--settle", type=float, default=0.35)
    parser.add_argument(
        "--countdown",
        type=float,
        default=0.0,
        help=(
            "Seconds to wait after detecting targets before testing; use this to "
            "Alt+Tab to the target app if you want it foreground when tests start"
        ),
    )
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="Test a specific window handle")
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "logs" / "spikes"),
        help="Where to write JSON + Markdown spike reports",
    )
    args = parser.parse_args()

    dpi_apply = spike_utils.enable_dpi_awareness()
    print("DPI awareness:", dpi_apply)
    print("Collecting DPI comparison (spawns child processes)...")
    dpi_modes = collect_dpi_modes()
    for mode, data in dpi_modes.items():
        if "error" in data:
            print(f"  DPI mode {mode}: ERROR {data['error']}")
        else:
            print(
                f"  DPI mode {mode}: awareness={(data.get('awareness') or {}).get('label')} "
                f"pyautogui={data.get('pyautogui_size')} "
                f"screenshot={data.get('screenshot_size')} "
                f"win32={data.get('win32_primary')}"
            )

    if args.launch:
        print(f"\nLaunching {args.launch} ...")
        launched = launch_app(args.launch)
        print(f"Launch detection result: {launched}")
        time.sleep(1.0)

    foreground = get_foreground_window_info()
    print("\nCurrent foreground:")
    if foreground:
        print(
            f"  hwnd={foreground.get('hwnd_hex')} exe={foreground.get('exe')} "
            f"title={foreground.get('title')!r} rect={foreground.get('rect')}"
        )
    else:
        print("  none")

    known, unclassified = detect_targets()
    print(f"\nDetected app windows ({len(known)}):")
    for entry in known:
        info = entry["info"]
        print(
            f"  [{entry['app']}] hwnd={info.get('hwnd_hex')} exe={info.get('exe')} "
            f"title={info.get('title')!r} rect={info.get('rect')} "
            f"minimized={info.get('minimized')}"
        )
    if unclassified:
        print(f"\nUnclassified msedge.exe windows ({len(unclassified)}):")
        for entry in unclassified:
            info = entry["info"]
            print(
                f"  hwnd={info.get('hwnd_hex')} title={info.get('title')!r} "
                f"rect={info.get('rect')} minimized={info.get('minimized')}"
            )

    targets_to_test: List[Dict[str, Any]] = []
    if args.hwnd:
        if not win32gui.IsWindow(args.hwnd):
            print(f"Window handle does not exist: {args.hwnd}")
            return 2
        targets_to_test = [
            {"app": "custom", "hwnd": args.hwnd, "info": spike_utils.describe_window(args.hwnd)}
        ]
    else:
        if args.app == "msedge-other":
            targets_to_test = unclassified[:1]
        elif args.app == "all":
            # Take the first detected window for each known app.
            by_app: Dict[str, Dict[str, Any]] = {}
            for entry in known:
                by_app.setdefault(entry["app"], entry)
            targets_to_test = list(by_app.values())
        else:
            targets_to_test = [entry for entry in known if entry["app"] == args.app][:1]

    if not targets_to_test:
        print(
            "\nNo target app window available to activation-test.\n"
            "Open an app first (Kodi/Netflix/Sportsnet/Rogers), or rerun with --launch kodi "
            "or --launch netflix. For Sportsnet/Rogers, open through your controller/server, "
            "wait for it to settle, then rerun this script (no --launch needed)."
        )
        if unclassified:
            print("If the open Edge window is your target app, rerun with: --app msedge-other")
        testable = spike_utils.list_testable_windows()
        if testable:
            print("\nOther non-helper windows currently open:")
            for info in testable[:20]:
                print(
                    f"  hwnd={info.get('hwnd_hex')} exe={info.get('exe')} "
                    f"title={info.get('title')!r}"
                )
        # Still write the diagnostic report even if no target was tested.
        report_no_target = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "dpi_awareness_apply": dpi_apply,
            "dpi_modes": dpi_modes,
            "foreground": foreground,
            "snapshot": snapshot_for_report(),
            "targets_tested": [],
            "unclassified_windows": unclassified,
            "activation_summary": {},
            "activation_results": [],
        }
        output_dir = Path(args.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        json_path = output_dir / f"stage1-{stamp}.json"
        md_path = output_dir / f"stage1-{stamp}.md"
        json_path.write_text(json.dumps(report_no_target, indent=2, default=str), encoding="utf-8")
        write_markdown(md_path, report_no_target)
        print(f"\nSaved diagnostic report: {json_path}\nSaved summary: {md_path}")
        return 2

    if args.countdown > 0:
        print(
            f"\nStarting activation tests in {args.countdown:.0f}s. "
            "If you want the target app foreground, Alt+Tab to it now..."
        )
        time.sleep(args.countdown)

    scenarios = (
        ["foreground", "minimized", "behind"]
        if args.scenario == "all"
        else [args.scenario]
    )

    distractor_proc = None
    distractor_hwnd = None
    if "behind" in scenarios:
        print("\nStarting distractor window for 'behind' scenario...")
        distractor_proc = activation._spawn_distractor()
        distractor_hwnd = activation._find_distractor_hwnd()
        if not distractor_hwnd:
            print("Warning: could not find distractor window; 'behind' scenario may fail.")

    results: List[Dict[str, Any]] = []
    try:
        for target in targets_to_test:
            hwnd = target["hwnd"]
            app_label = target["app"]
            print(f"\n=== Testing [{app_label}] hwnd={hex(hwnd)} ===")
            print(f"    title={target['info'].get('title')!r} exe={target['info'].get('exe')}")
            for iteration in range(1, args.iterations + 1):
                for scenario in scenarios:
                    record = activation.run_scenario(
                        hwnd, scenario, args.method, args.settle, distractor_hwnd
                    )
                    record["iteration"] = iteration
                    record["app"] = app_label
                    record["window_title"] = target["info"].get("title")
                    record["window_exe"] = target["info"].get("exe")
                    results.append(record)
                    status = "PASS" if record.get("success") else "FAIL"
                    used = (record.get("activation") or {}).get("method_used")
                    print(
                        f"  iter={iteration} scenario={scenario} -> {status} "
                        f"used={used} elapsed={record.get('elapsed_ms')}ms "
                        f"rect_changed={record.get('rect_changed')} "
                        f"attempts={(record.get('activation') or {}).get('attempts')}"
                    )
                    if not record.get("success"):
                        print("    detail:", json.dumps(record, default=str))
    finally:
        if distractor_proc is not None:
            distractor_proc.terminate()
            try:
                distractor_proc.wait(timeout=2)
            except Exception:
                distractor_proc.kill()

    summary = summarize_results(results)
    print("\n=== Activation Summary ===")
    print(json.dumps(summary, indent=2))

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "dpi_awareness_apply": dpi_apply,
        "dpi_modes": dpi_modes,
        "foreground": foreground,
        "snapshot": snapshot_for_report(),
        "targets_tested": targets_to_test,
        "unclassified_windows": unclassified,
        "method": args.method,
        "iterations": args.iterations,
        "scenarios": scenarios,
        "activation_summary": summary,
        "activation_results": results,
    }
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = output_dir / f"stage1-{stamp}.json"
    md_path = output_dir / f"stage1-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    write_markdown(md_path, report)
    print(f"\nSaved full report: {json_path}")
    print(f"Saved summary: {md_path}")

    failures = sum(1 for record in results if not record.get("success"))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
