from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

logger = logging.getLogger("htpc")

DEFAULT_CDP_PORT = 9222
APP_ROOT = Path(__file__).resolve().parent.parent


def get_cdp_port() -> int:
    raw = os.environ.get("HTPC_CDP_PORT", str(DEFAULT_CDP_PORT))
    try:
        port = int(raw)
    except ValueError:
        logger.warning("edge.cdp_port.invalid value=%r using=%s", raw, DEFAULT_CDP_PORT)
        return DEFAULT_CDP_PORT
    if not (1 <= port <= 65535):
        logger.warning("edge.cdp_port.out_of_range value=%r using=%s", raw, DEFAULT_CDP_PORT)
        return DEFAULT_CDP_PORT
    return port


def get_cdp_endpoint(port: Optional[int] = None) -> str:
    return f"http://127.0.0.1:{port or get_cdp_port()}"


def get_edge_executable() -> str:
    """Locate msedge.exe via env override, known install paths, or PATH."""
    candidates: List[str] = []
    env_exe = os.environ.get("HTPC_EDGE_EXE")
    if env_exe:
        candidates.append(env_exe)
    candidates.extend(
        [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ]
    )
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    for name in ("msedge.exe", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError(
        "Could not find msedge.exe. Set HTPC_EDGE_EXE to the full path of msedge.exe."
    )


def get_edge_user_data_dir() -> Path:
    """Return the dedicated persistent Edge profile directory.

    A dedicated user-data-dir is required on modern Chromium/Edge (136+) for
    --remote-debugging-port to be honored.
    """
    configured = os.environ.get("HTPC_EDGE_USER_DATA_DIR")
    path = Path(configured).expanduser() if configured else APP_ROOT / "edge-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_edge_args(
    app_id: Optional[str] = None,
    app_url: Optional[str] = None,
    port: Optional[int] = None,
) -> List[str]:
    """Build Edge launch arguments using a dedicated profile and one app mode."""
    port = port or get_cdp_port()
    user_data_dir = get_edge_user_data_dir()

    # Default to URL app mode because a brand-new profile will not have the old
    # profile's installed PWAs yet. Set HTPC_EDGE_APP_MODE=id to use --app-id
    # after installing the PWAs into the dedicated profile.
    mode = os.environ.get("HTPC_EDGE_APP_MODE", "url").strip().lower()
    if not app_url:
        mode = "id"

    args = [
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-mode",
        "--disable-sync",
        "--disable-features=msEdgeStartupBoost,msEdgeFirstRunExperience,msEdgeSyncPromo,msEdgeImplicitSignin",
        "--remote-allow-origins=*",
        "--start-maximized",
        "--disable-session-crashed-bubble",
    ]
    if mode == "id" and app_id:
        args.append(f"--app-id={app_id}")
    elif app_url:
        args.append(f"--app={app_url}")
    elif app_id:
        args.append(f"--app-id={app_id}")
    return args


def launch_edge_process(
    app_id: Optional[str] = None,
    app_url: Optional[str] = None,
    port: Optional[int] = None,
) -> Dict[str, Any]:
    """Launch Edge and return process/path metadata without waiting for CDP."""
    edge_exe = get_edge_executable()
    port = port or get_cdp_port()
    user_data_dir = get_edge_user_data_dir()
    args = build_edge_args(app_id=app_id, app_url=app_url, port=port)
    logger.info(
        "edge.launch exe=%s port=%s user_data_dir=%s args=%s",
        edge_exe,
        port,
        user_data_dir,
        args,
    )
    process = subprocess.Popen([edge_exe] + args)
    logger.info("edge.launch.process_started pid=%s", process.pid)
    return {
        "process": process,
        "exe": edge_exe,
        "args": args,
        "port": port,
        "user_data_dir": str(user_data_dir),
    }


def wait_for_cdp_ready(
    port: Optional[int] = None,
    timeout: float = 25.0,
    process: Optional[subprocess.Popen] = None,
    poll: float = 0.25,
) -> Dict[str, Any]:
    """Poll Edge's /json/version endpoint until CDP is ready or timeout."""
    port = port or get_cdp_port()
    endpoint = get_cdp_endpoint(port)
    url = f"{endpoint}/json/version"
    start = time.monotonic()
    last_error: Optional[str] = None

    while True:
        elapsed = time.monotonic() - start
        try:
            with urllib.request.urlopen(url, timeout=1.5) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
            return {
                "ok": True,
                "endpoint": endpoint,
                "url": url,
                "elapsed": round(time.monotonic() - start, 3),
                "info": {
                    "Browser": payload.get("Browser"),
                    "Protocol-Version": payload.get("Protocol-Version"),
                    "User-Agent": payload.get("User-Agent"),
                    "webSocketDebuggerUrl": payload.get("webSocketDebuggerUrl"),
                }
                if isinstance(payload, dict)
                else {},
            }
        except Exception as exc:
            last_error = str(exc)

        if process is not None:
            returncode = process.poll()
            if returncode is not None:
                return {
                    "ok": False,
                    "endpoint": endpoint,
                    "url": url,
                    "elapsed": round(time.monotonic() - start, 3),
                    "error": (
                        f"Edge process exited early with returncode={returncode}; "
                        f"last CDP error={last_error}"
                    ),
                }

        remaining = timeout - (time.monotonic() - start)
        if remaining <= 0:
            return {
                "ok": False,
                "endpoint": endpoint,
                "url": url,
                "elapsed": round(time.monotonic() - start, 3),
                "error": f"CDP not ready within {timeout:.1f}s: {last_error}",
            }
        time.sleep(min(poll, remaining))


def connect_over_cdp_with_retry(
    playwright: Any,
    port: Optional[int] = None,
    timeout: float = 15.0,
    attempts: int = 3,
) -> Any:
    """Connect Playwright to Edge CDP with retries on transient refusal."""
    endpoint = get_cdp_endpoint(port)
    deadline = time.monotonic() + timeout
    last_exc: Optional[BaseException] = None
    for attempt in range(1, attempts + 1):
        try:
            logger.info(
                "playwright.connect.attempt attempt=%s endpoint=%s",
                attempt,
                endpoint,
            )
            return playwright.chromium.connect_over_cdp(
                endpoint,
                timeout=min(10000, max(1000, int(timeout * 1000))),
            )
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "playwright.connect.attempt_failed attempt=%s endpoint=%s error=%s",
                attempt,
                endpoint,
                exc,
            )
            remaining = deadline - time.monotonic()
            if remaining <= 0 or attempt >= attempts:
                break
            time.sleep(min(0.75, remaining))
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("connect_over_cdp failed with no exception")


def wait_for_matching_page(
    context: Any,
    app_url: Optional[str],
    title_keyword: Optional[str],
    timeout: float = 10.0,
    poll: float = 0.25,
) -> Tuple[Optional[Any], List[Dict[str, Any]]]:
    """Wait for and return the Playwright page matching the app URL/title."""
    parsed = urlparse(app_url or "")
    host = (parsed.hostname or "").lower()
    base_domain = ""
    if host:
        parts = host.split(".")
        if len(parts) >= 2:
            base_domain = ".".join(parts[-2:])
        else:
            base_domain = host
    keyword = (title_keyword or "").lower()
    deadline = time.monotonic() + timeout

    last_pages: List[Any] = []
    last_page_info: List[Dict[str, Any]] = []
    while True:
        try:
            pages = list(context.pages)
        except Exception:
            pages = []
        last_pages = pages
        best_page = None
        best_score = -10_000
        last_page_info = []

        for page in pages:
            try:
                url = page.url or ""
            except Exception:
                url = ""
            try:
                title = page.title() or ""
            except Exception:
                title = ""
            url_lower = url.lower()
            title_lower = title.lower()
            score = 0
            if url.startswith(("http://", "https://")):
                score += 1
            if host and host in url_lower:
                score += 10
            elif base_domain and base_domain in url_lower:
                score += 5
            if keyword and keyword in title_lower:
                score += 3
            if url.startswith(("edge://", "about:", "chrome://")):
                score -= 5
            last_page_info.append(
                {
                    "url": url,
                    "title": title,
                    "score": score,
                    "is_http": url.startswith(("http://", "https://")),
                }
            )
            if score > best_score:
                best_score = score
                best_page = page

        if best_page is not None and best_score >= 4:
            return best_page, last_page_info

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll, remaining))

    # Fallback: if there is exactly one HTTP page open, use it.
    http_pages = [
        page
        for page, info in zip(last_pages, last_page_info)
        if info.get("is_http")
    ]
    if len(http_pages) == 1:
        return http_pages[0], last_page_info
    return None, last_page_info
