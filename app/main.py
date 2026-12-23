import win32file
import win32com.client
import win32gui
from fastapi import FastAPI
from fastapi.responses import JSONResponse
import subprocess
import sys
import os
import time

from app.artifacts import capture_desktop_artifact, capture_failure_artifacts
from app.diagnostics import get_diagnostics, get_foreground_window_info
from app.edge import (
    connect_over_cdp_with_retry,
    get_cdp_endpoint,
    get_cdp_port,
    launch_edge_process,
    wait_for_cdp_ready,
    wait_for_matching_page,
)
from app.logging_setup import configure_logging
from app.taskbar import find_and_click_taskbar_icon
from app.win_utils import (
    enable_dpi_awareness,
    ensure_foreground,
    is_edge_app_window,
    is_kodi_window,
    is_netflix_window,
    is_shell_overlay,
    wait_for_window,
)

# Must happen before importing/using pyautogui so screen/mouse coordinates are
# physical pixels at the HTPC's 150% display scaling.
_DPI_AWARENESS_STATUS = enable_dpi_awareness()

import pyautogui
import pyscreeze

pyautogui.FAILSAFE = False  # Disable the fail-safe feature to allow clicking corners
app = FastAPI()
logger = configure_logging()
logger.info("dpi.awareness status=%s", _DPI_AWARENESS_STATUS)
TASKBAR_FALLBACK_ENABLED = (
    os.environ.get("HTPC_ENABLE_TASKBAR_FALLBACK", "1") != "0"
)

SPORTSNET_APP_ID = "lmededjlgacbieknclhjdlppjnkjaokh"
SPORTSNET_APP_URL = "https://watch.sportsnet.ca/?shell=1"
SPORTSNET_ICON = "app/icons/sportsnet_icon.png"
ROGERS_APP_ID = "madbkaifpnflfdmifjkomecjmjcmphmk"
ROGERS_APP_URL = "https://rogersxfinitystream.rogers.com/"
ROGERS_ICON = "app/icons/rogers_icon.png"
EDGE_GENERIC_ICON = "app/icons/edge_icon.png"
SPORTSNET_TASKBAR_ICONS = [SPORTSNET_ICON, EDGE_GENERIC_ICON]
ROGERS_TASKBAR_ICONS = [ROGERS_ICON, EDGE_GENERIC_ICON]


@app.middleware("http")
async def _log_requests(request, call_next):
    start = time.monotonic()
    client = request.client.host if request.client else "-"
    logger.debug(
        "request.start method=%s path=%s client=%s",
        request.method,
        request.url.path,
        client,
    )
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "request.error method=%s path=%s duration=%.3fs",
            request.method,
            request.url.path,
            time.monotonic() - start,
        )
        raise
    duration = time.monotonic() - start
    logger.info(
        "request.end method=%s path=%s status=%s duration=%.3fs",
        request.method,
        request.url.path,
        response.status_code,
        duration,
    )
    return response


def _log_foreground(stage: str) -> None:
    """Log the current foreground window for diagnostics."""
    try:
        info = get_foreground_window_info()
        if info:
            logger.debug(
                "foreground stage=%s hwnd=%s title=%r class=%r exe=%s pid=%s minimized=%s",
                stage,
                info.get("hwnd_hex"),
                info.get("title"),
                info.get("class_name"),
                info.get("exe"),
                info.get("pid"),
                info.get("minimized"),
            )
        else:
            logger.debug("foreground stage=%s none", stage)
    except Exception as exc:
        logger.debug("foreground stage=%s unavailable error=%s", stage, exc)


def _capture_screen(stage: str, label: str, extra=None, force: bool = False):
    """Capture a desktop screenshot + metadata for visual verification.

    Default behavior captures failures only:
      HTPC_CAPTURE_SCREENSHOTS=failures (default) | all | off
    Manual/debug calls can pass force=True to always capture.
    """
    mode = os.environ.get("HTPC_CAPTURE_SCREENSHOTS", "failures").strip().lower()
    is_failure = any(
        token in label.lower() for token in ("failed", "error", "not_found")
    )
    if not force:
        if mode in ("off", "none", "0", "false", "no"):
            logger.debug(
                "screenshot.skipped stage=%s label=%s reason=mode_off",
                stage,
                label,
            )
            return {"skipped": True, "reason": "mode_off"}
        if mode not in ("all", "always", "1", "true", "yes") and not is_failure:
            logger.debug(
                "screenshot.skipped stage=%s label=%s reason=non_failure",
                stage,
                label,
            )
            return {"skipped": True, "reason": "non_failure"}

    payload = dict(extra or {})
    try:
        payload.setdefault("foreground", get_foreground_window_info())
    except Exception as exc:
        payload["foreground_error"] = str(exc)
    artifacts = capture_desktop_artifact(stage, label, payload)
    logger.info(
        "screenshot.captured stage=%s label=%s png=%s json=%s error=%s",
        stage,
        label,
        artifacts.get("screenshot"),
        artifacts.get("json"),
        artifacts.get("error"),
    )
    return artifacts


def _log_page_state(stage: str, page) -> None:
    """Log current Playwright page URL/title, best effort."""
    if page is None:
        logger.debug("page.state stage=%s page=none", stage)
        return
    try:
        url = page.url
    except Exception as exc:
        url = f"<unavailable: {exc}>"
    try:
        title = page.title()
    except Exception as exc:
        title = f"<unavailable: {exc}>"
    logger.debug("page.state stage=%s url=%s title=%r", stage, url, title)


@app.get("/")
def read_root():
    return {"message": "Hello from windows UI automation on family room tv"}

def _close_all_windows():
    """Close all open windows by sending Alt+F4 to each one."""
   # close edge, kodi and netflix
    logger.info("app.close_all.start")
    _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    logger.info("app.close_all.done")

def _taskbar_focus_fallback(stage, info, taskbar_icon, timeout=10.0):
    """Click the app's taskbar icon via masked CV and verify the target comes forward.

    This is the reliable path when a shell overlay (tablet-mode Start/Search)
    holds the foreground, because clicking the taskbar icon dismisses it.
    """
    icons = taskbar_icon if isinstance(taskbar_icon, (list, tuple)) else [taskbar_icon]
    logger.info("window.taskbar_fallback stage=%s icons=%s", stage, icons)
    clicked = _click_taskbar_icon(icons, timeout=timeout)
    logger.info("window.taskbar_fallback_result stage=%s clicked=%s", stage, clicked)
    hwnd = info.get("hwnd") if info else None
    verification = None
    if clicked and hwnd:
        verification = ensure_foreground(hwnd, timeout=2.5)
        logger.info(
            "window.taskbar_fallback_verify stage=%s success=%s method=%s rounds=%s attempts=%s",
            stage,
            verification.get("success"),
            verification.get("method_used"),
            verification.get("rounds"),
            verification.get("attempts"),
        )
    succeeded = (
        bool(clicked and verification and verification.get("success"))
        if hwnd
        else bool(clicked)
    )
    _log_foreground(f"{stage}.after_taskbar_fallback")
    _capture_screen(
        stage,
        "after_taskbar_fallback_success"
        if succeeded
        else "after_taskbar_fallback_failed",
        {
            "clicked": clicked,
            "target": info,
            "verification": verification,
        },
    )
    return succeeded


def _activate_or_fallback(stage, info, taskbar_icon=None, fallback_timeout=10.0):
    """Focus a found target window with Win32 APIs, with taskbar CV fallback."""
    if info is None:
        logger.warning("window.not_found stage=%s", stage)
        _log_foreground(f"{stage}.window_not_found")
        _capture_screen(stage, "window_not_found")
        if TASKBAR_FALLBACK_ENABLED and taskbar_icon:
            return _taskbar_focus_fallback(
                stage, None, taskbar_icon, timeout=fallback_timeout
            )
        return False

    hwnd = info.get("hwnd")
    logger.info(
        "window.found stage=%s hwnd=%s title=%r class=%r exe=%s pid=%s rect=%s minimized=%s",
        stage,
        info.get("hwnd_hex"),
        info.get("title"),
        info.get("class_name"),
        info.get("exe"),
        info.get("pid"),
        info.get("rect"),
        info.get("minimized"),
    )

    overlay_blocking = False
    try:
        fg = get_foreground_window_info()
    except Exception:
        fg = None
    if is_shell_overlay(fg):
        overlay_blocking = True
        logger.info(
            "window.overlay_blocking stage=%s foreground_title=%r foreground_exe=%s",
            stage,
            (fg or {}).get("title"),
            (fg or {}).get("exe"),
        )
        if TASKBAR_FALLBACK_ENABLED and taskbar_icon:
            if _taskbar_focus_fallback(
                stage, info, taskbar_icon, timeout=fallback_timeout
            ):
                return True
            logger.warning(
                "window.taskbar_fallback_failed_with_overlay stage=%s; trying Win32 activation anyway",
                stage,
            )

    activation = ensure_foreground(hwnd)
    logger.info(
        "window.activate stage=%s hwnd=%s success=%s method=%s rounds=%s attempts=%s",
        stage,
        info.get("hwnd_hex"),
        activation.get("success"),
        activation.get("method_used"),
        activation.get("rounds"),
        activation.get("attempts"),
    )
    _log_foreground(f"{stage}.after_activate")
    _capture_screen(
        stage,
        "after_activate_success" if activation.get("success") else "after_activate_failed",
        {"target": info, "activation": activation},
    )
    if activation.get("success"):
        return True

    if (
        TASKBAR_FALLBACK_ENABLED
        and taskbar_icon
        and not (overlay_blocking and TASKBAR_FALLBACK_ENABLED)
    ):
        return _taskbar_focus_fallback(
            stage, info, taskbar_icon, timeout=fallback_timeout
        )

    return False


def _launch_netflix():
    """Launch Netflix and bring its window to the foreground."""
    app_id = "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App"
    logger.info("app.launch stage=netflix.start app_id=%s", app_id)
    _log_foreground("netflix.before_launch")
    # launch windows start tile app
    try:
        completed = subprocess.run([
            "explorer.exe",
            f"shell:appsFolder\\{app_id}"
        ])
        logger.info(
            "app.launch stage=netflix.explorer_done returncode=%s",
            completed.returncode,
        )
    except Exception:
        logger.exception("app.launch stage=netflix.explorer_failed")
        raise

    info = wait_for_window(is_netflix_window, timeout=15.0)
    found = _activate_or_fallback(
        "netflix",
        info,
        taskbar_icon='app/icons/netflix_icon.png',
    )
    logger.info("app.launch stage=netflix.done found=%s", found)
    return found

def _launch_kodi():
    """Launch Kodi and bring its window to the foreground."""
    logger.info("app.launch stage=kodi.start")
    _log_foreground("kodi.before_launch")
    # First, kill any existing msedge.exe to free the screen for Kodi
    _kill_processes_by_name(["msedge.exe"])
    KODI_EXE = r"C:\Program Files\Kodi\kodi.exe"
    try:
        process = subprocess.Popen([KODI_EXE])
        logger.info("app.launch stage=kodi.process_started pid=%s", process.pid)
    except Exception:
        logger.exception("app.launch stage=kodi.process_failed exe=%s", KODI_EXE)
        raise

    info = wait_for_window(is_kodi_window, timeout=10.0)
    found = _activate_or_fallback(
        "kodi",
        info,
        taskbar_icon='app/icons/kodi_icon.png',
    )
    logger.info("app.launch stage=kodi.done found=%s", found)
    return found

def _click_new_taskbar_button(before_img, timeout: float = 10.0) -> bool:
    """Compare taskbar screenshots to find a newly appeared button and click it.
    before_img: full pyautogui screenshot taken before the app was launched.
    Returns True if a change was found and clicked."""
    from PIL import ImageChops
    screen_w, screen_h = pyautogui.size()
    taskbar_h = 60
    before_crop = before_img.crop((0, screen_h - taskbar_h, screen_w, screen_h))

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        after = pyautogui.screenshot()
        after_crop = after.crop((0, screen_h - taskbar_h, screen_w, screen_h))

        diff = ImageChops.difference(before_crop, after_crop)
        bbox = diff.getbbox()  # bounding box of changed pixels, or None

        if bbox:
            cx = (bbox[0] + bbox[2]) // 2
            cy = screen_h - taskbar_h + (bbox[1] + bbox[3]) // 2
            logger.info(
                "taskbar.new_button_click x=%s y=%s bbox=%s",
                cx,
                cy,
                bbox,
            )
            pyautogui.click(cx, cy)
            # pyautogui.moveTo(pyautogui.size().width - 10, pyautogui.size().height - 10, 1)  # Move away to avoid hover effects
            return True

        time.sleep(0.3)

    logger.info("taskbar.new_button_timeout timeout=%s", timeout)
    return False

def _click_taskbar_icon(icon_path, timeout: float = 10.0) -> bool:
    """Find one of the given taskbar icons via masked CV and click it."""
    if isinstance(icon_path, (str, os.PathLike)):
        icons = [str(icon_path)]
    else:
        icons = [str(item) for item in icon_path]
    logger.debug(
        "taskbar.find.start icons=%s timeout=%.1fs",
        icons,
        timeout,
    )
    result = find_and_click_taskbar_icon(icons, timeout=timeout)
    if result.get("clicked"):
        logger.info(
            "taskbar.find.found icon=%s mse=%.2f x=%.1f y=%.1f attempts=%s mask=%s",
            result.get("icon"),
            result.get("mse", -1.0),
            result.get("x", -1.0),
            result.get("y", -1.0),
            result.get("attempts"),
            result.get("mask_kind"),
        )
        return True
    logger.warning(
        "taskbar.find.not_found icons=%s timeout=%.1fs attempts=%s best_seen=%s error=%s",
        icons,
        timeout,
        result.get("attempts"),
        result.get("best_seen"),
        result.get("error"),
    )
    return False

def _launch_edge_window(app_id: str, app_url: str, window_title_keyword: str, taskbar_icon: str) -> bool:
    """Kill existing msedge, launch the Edge app with CDP, and focus its window."""
    logger.info(
        "app.launch stage=edge.start app_id=%s url=%s title_keyword=%s taskbar_icon=%s",
        app_id,
        app_url,
        window_title_keyword,
        taskbar_icon,
    )
    _log_foreground("edge.before_launch")
    try:
        _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    except Exception as e:
        logger.exception("app.launch stage=edge.kill_failed error=%s", e)

    try:
        launch = launch_edge_process(app_id=app_id, app_url=app_url)
    except Exception:
        logger.exception("app.launch stage=edge.process_failed")
        raise

    process = launch["process"]
    port = launch["port"]
    logger.info(
        "app.launch stage=edge.process_started pid=%s port=%s",
        process.pid,
        port,
    )

    info = wait_for_window(is_edge_app_window, timeout=20.0)
    if info is not None and window_title_keyword:
        if window_title_keyword.lower() not in (info.get("title") or "").lower():
            logger.warning(
                "window.title_mismatch stage=edge expected_keyword=%s actual_title=%r actual_hwnd=%s",
                window_title_keyword,
                info.get("title"),
                info.get("hwnd_hex"),
            )
    found = _activate_or_fallback("edge", info, taskbar_icon=taskbar_icon)

    cdp = wait_for_cdp_ready(port=port, timeout=25.0, process=process)
    if cdp.get("ok"):
        cdp_info = cdp.get("info") or {}
        logger.info(
            "edge.cdp_ready ok=True endpoint=%s elapsed=%.2fs browser=%r",
            cdp.get("endpoint"),
            cdp.get("elapsed", 0.0),
            cdp_info.get("Browser"),
        )
    else:
        logger.error(
            "edge.cdp_ready ok=False endpoint=%s elapsed=%s error=%s",
            cdp.get("endpoint"),
            cdp.get("elapsed"),
            cdp.get("error"),
        )
        raise RuntimeError(f"Edge CDP not ready: {cdp.get('error')}")

    logger.info("app.launch stage=edge.done found=%s", found)
    return found


def _close_internal_edge_pages(context, keep_page, stage):
    """Close Edge first-run/sync/internal pages that can cover the target page."""
    closed = []
    try:
        pages = list(context.pages)
    except Exception:
        return closed
    for candidate in pages:
        if candidate is keep_page:
            continue
        try:
            url = candidate.url or ""
        except Exception:
            continue
        if url.startswith(("edge://", "about:")):
            try:
                candidate.close()
                closed.append(url)
            except Exception as exc:
                logger.warning(
                    "page.close_internal_failed stage=%s url=%s error=%s",
                    stage,
                    url,
                    exc,
                )
    if closed:
        logger.info("page.internal_closed stage=%s urls=%s", stage, closed)
    return closed


def _connect_edge_page(p, stage, app_url, title_keyword, taskbar_icon=None):
    """Connect over CDP, select the matching app page, and verify foreground."""
    port = get_cdp_port()
    logger.info(
        "playwright.connect stage=%s endpoint=%s",
        stage,
        get_cdp_endpoint(port),
    )
    browser = connect_over_cdp_with_retry(p, port=port, timeout=15.0)
    context = browser.contexts[0] if browser.contexts else browser.new_context()

    # Dismiss any Edge sync/first-run dialog that is already open before we
    # look for the app page.
    _close_internal_edge_pages(context, None, stage)

    page, pages_info = wait_for_matching_page(
        context,
        app_url=app_url,
        title_keyword=title_keyword,
        timeout=10.0,
    )
    logger.info(
        "page.select stage=%s selected_url=%s",
        stage,
        getattr(page, "url", None) if page is not None else None,
    )
    logger.debug("page.select.pages stage=%s pages=%s", stage, pages_info)
    if page is None:
        _capture_screen(stage, "page_select_failed", {"pages": pages_info})
        raise RuntimeError(
            f"No matching Edge page found for {stage}; pages={pages_info}"
        )

    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        logger.debug("page.load_state stage=%s state=domcontentloaded ok", stage)
    except Exception as exc:
        logger.warning("page.load_state stage=%s error=%s", stage, exc)

    # Edge may open onboarding/sync dialogs asynchronously slightly after the
    # target page appears. Close them briefly before focusing the target.
    for _ in range(4):
        if not _close_internal_edge_pages(context, page, stage):
            break
        time.sleep(0.25)

    _log_page_state(f"{stage}.connected", page)
    try:
        title = page.title()
    except Exception:
        title = ""
    try:
        page_url = page.url
    except Exception:
        page_url = ""
    logger.debug("browser.title stage=%s title=%r url=%s", stage, title, page_url)

    try:
        page.bring_to_front()
        logger.debug("page.bring_to_front stage=%s ok", stage)
    except Exception as exc:
        logger.warning("page.bring_to_front stage=%s failed error=%s", stage, exc)
    _close_internal_edge_pages(context, page, stage)

    info = wait_for_window(
        lambda candidate: is_edge_app_window(candidate, title_keyword),
        timeout=2.0,
    )
    fg = None
    try:
        fg = get_foreground_window_info()
    except Exception:
        pass
    if info is not None and (not fg or fg.get("hwnd") != info.get("hwnd")):
        logger.warning(
            "page.foreground_mismatch stage=%s target_hwnd=%s foreground_hwnd=%s foreground_title=%r foreground_exe=%s; activating",
            stage,
            info.get("hwnd_hex"),
            (fg or {}).get("hwnd_hex"),
            (fg or {}).get("title"),
            (fg or {}).get("exe"),
        )
        _activate_or_fallback(
            f"{stage}_post_connect",
            info,
            taskbar_icon=taskbar_icon,
            fallback_timeout=5.0,
        )
    else:
        _log_foreground(f"{stage}.after_page_select")

    _capture_screen(
        stage,
        "after_page_select",
        {"url": page_url, "title": title, "pages": pages_info},
    )
    return page, title


def _sign_in(page):
    """Perform the full sign-in flow on the given Playwright page.
    Skips if already signed in. Raises if any step fails."""
    logger.info("auth.start")
    try:
        page.locator("button.profile-icon").wait_for(state="visible", timeout=3000)
        logger.info("auth.already_signed_in")
        return  # Already signed in
    except Exception:
        logger.info("auth.profile_icon_not_found_proceeding")
        pass  # Not signed in, proceed

    sign_in = page.locator("a.btn-sign-in")
    sign_in.wait_for(state="visible", timeout=10000)
    logger.info("auth.click_sign_in")
    sign_in.click()

    tv_provider = page.locator('p[dir="auto"]', has_text="Sign in through your TV provider account")
    tv_provider.wait_for(state="visible", timeout=10000)
    logger.info("auth.click_tv_provider")
    tv_provider.click()

    rogers = page.locator('a[aria-label="Rogers"]')
    rogers.wait_for(state="visible", timeout=10000)
    logger.info("auth.click_rogers_provider")
    rogers.click()

    logger.info(
        "auth.credentials_present username=%s password=%s",
        bool(os.environ.get("ROGERS_USERNAME")),
        bool(os.environ.get("ROGERS_PASSWORD")),
    )
    page.locator('#UserName').wait_for(state="visible", timeout=15000)
    page.locator('#UserName').fill(os.environ["ROGERS_USERNAME"])
    page.locator('#UserPassword').fill(os.environ["ROGERS_PASSWORD"])
    page.locator('#Login').click()
    logger.info("auth.login_submitted")

def _kill_processes_by_name(process_names):
    """Kill all processes matching any of the given names."""
    for name in process_names:
        logger.debug("process.kill.start name=%s", name)
        try:
            completed = subprocess.run(
                ["taskkill", "/F", "/IM", name],
                shell=True,
                check=True,
                capture_output=True,
                text=True,
            )
            logger.debug(
                "process.kill.ok name=%s returncode=%s",
                name,
                completed.returncode,
            )
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or "").strip()
            if e.returncode == 128 and "not found" in stderr.lower():
                logger.debug(
                    "process.kill.not_running name=%s returncode=%s",
                    name,
                    e.returncode,
                )
            else:
                logger.warning(
                    "process.kill.failed name=%s returncode=%s stderr=%r",
                    name,
                    e.returncode,
                    stderr,
                )
        except Exception as e:
            logger.exception("process.kill.error name=%s error=%s", name, e)

@app.post("/netflix")
def netflix_automation():
    logger.info("endpoint.netflix.start")
    try:
        # first, ensure edge and kodi processes are killed to free up resources and avoid confusion with taskbar icons
        _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    except Exception as e:
        logger.exception("endpoint.netflix.kill_failed error=%s", e)

    try:
        found = _launch_netflix()
    except Exception as e:
        logger.exception("endpoint.netflix.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Netflix: {e}"})

    logger.info("endpoint.netflix.done found=%s", found)
    return {"window_found": found}

@app.post("/sportsnet")
def sportsnet_automation():
    logger.info("endpoint.sportsnet.start")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        logger.exception("endpoint.sportsnet.import_failed")
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id=SPORTSNET_APP_ID,
            app_url=SPORTSNET_APP_URL,
            window_title_keyword="sportsnet",
            taskbar_icon=SPORTSNET_TASKBAR_ICONS)
    except Exception as e:
        logger.exception("endpoint.sportsnet.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            page, title = _connect_edge_page(
                p,
                "sportsnet",
                SPORTSNET_APP_URL,
                "sportsnet",
                taskbar_icon=SPORTSNET_TASKBAR_ICONS,
            )
            _sign_in(page)
            _log_page_state("sportsnet.after_sign_in", page)
    except Exception as e:
        logger.exception("endpoint.sportsnet.playwright_failed error=%s", e)
        if page is not None:
            artifacts = capture_failure_artifacts(
                page,
                "sportsnet",
                e,
                selectors={
                    "profile_icon": "button.profile-icon",
                    "sign_in": "a.btn-sign-in",
                    "tv_provider": 'p[dir="auto"]',
                    "rogers_provider": 'a[aria-label="Rogers"]',
                    "username": "#UserName",
                    "password": "#UserPassword",
                    "login": "#Login",
                },
            )
            logger.info("failure.artifacts stage=sportsnet json=%s screenshot=%s", artifacts.get("json"), artifacts.get("screenshot"))
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    logger.info("endpoint.sportsnet.done found=%s title=%r", found, title)
    return {"window_found": found, "browser_title": title, "signed_in": True}

@app.post("/rogers")
def rogers_automation():
    logger.info("endpoint.rogers.start")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        logger.exception("endpoint.rogers.import_failed")
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id=ROGERS_APP_ID,
            app_url=ROGERS_APP_URL,
            window_title_keyword="rogers",
            taskbar_icon=ROGERS_TASKBAR_ICONS)
    except Exception as e:
        logger.exception("endpoint.rogers.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            page, title = _connect_edge_page(
                p,
                "rogers",
                ROGERS_APP_URL,
                "rogers",
                taskbar_icon=ROGERS_TASKBAR_ICONS,
            )
    except Exception as e:
        logger.exception("endpoint.rogers.playwright_failed error=%s", e)
        if page is not None:
            artifacts = capture_failure_artifacts(
                page,
                "rogers",
                e,
                selectors={
                    "profile_icon": "button.profile-icon",
                    "sign_in": "a.btn-sign-in",
                },
            )
            logger.info("failure.artifacts stage=rogers json=%s screenshot=%s", artifacts.get("json"), artifacts.get("screenshot"))
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    logger.info("endpoint.rogers.done found=%s title=%r", found, title)
    return {"window_found": found, "browser_title": title, "signed_in": True}


@app.post("/sportsnet/{team}")
def sportsnet_team(team: str):
    logger.info("endpoint.sportsnet_team.start team=%r", team)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        logger.exception("endpoint.sportsnet_team.import_failed")
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id=SPORTSNET_APP_ID,
            app_url=SPORTSNET_APP_URL,
            window_title_keyword="sportsnet",
            taskbar_icon=SPORTSNET_TASKBAR_ICONS)
    except Exception as e:
        logger.exception("endpoint.sportsnet_team.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            page, title = _connect_edge_page(
                p,
                "sportsnet_team",
                SPORTSNET_APP_URL,
                "sportsnet",
                taskbar_icon=SPORTSNET_TASKBAR_ICONS,
            )
            _sign_in(page)
            _log_page_state("sportsnet_team.after_sign_in", page)

            # Find a  game in the event list and click it
            logger.info("sportsnet_team.select_game team=%r", team)
            game_link = page.locator(f'ul[role="list"] a.event-packshot-item[aria-label*="{team}" i]').first
            game_link.wait_for(state="visible", timeout=5000)
            game_label = game_link.get_attribute("aria-label")
            logger.info("sportsnet_team.game_selected label=%r", game_label)
            game_link.click()

            logger.info("sportsnet_team.click_watch_live")
            watch_live = page.locator('a.cta-btn span:text-matches("Watch Live|Watch Channel")').first
            watch_live.wait_for(state="visible", timeout=5000)
            watch_live.click()

            logger.info("sportsnet_team.wait_video")
            video = page.locator('video')
            video.wait_for(state="attached", timeout=15000)
            video.hover()

            logger.info("sportsnet_team.click_fullscreen")
            fullscreen = page.locator('button[aria-label="Full Screen"]')
            fullscreen.wait_for(state="visible", timeout=10000)
            fullscreen.click()
            # fullscreen.click()
            # pyautogui.moveTo(pyautogui.size().width - 110, pyautogui.size().height - 40, 1)
            time.sleep(0.2)
            # pyautogui.click()  # Click to dismiss any hover overlays
            # send F11
            logger.info("sportsnet_team.send_f11")
            pyautogui.press("f11")
            pyautogui.moveTo(pyautogui.size().width, pyautogui.size().height - 200, 0.25)  # Move away to avoid hover effects
            _log_foreground("sportsnet_team.after_fullscreen")
            
    except Exception as e:
        logger.exception("endpoint.sportsnet_team.playwright_failed error=%s", e)
        if page is not None:
            artifacts = capture_failure_artifacts(
                page,
                "sportsnet_team",
                e,
                selectors={
                    "profile_icon": "button.profile-icon",
                    "sign_in": "a.btn-sign-in",
                    "event_link": f'ul[role="list"] a.event-packshot-item[aria-label*="{team}" i]',
                    "watch_live": 'a.cta-btn span',
                    "video": "video",
                    "fullscreen": 'button[aria-label="Full Screen"]',
                },
                extra={"team": team},
            )
            logger.info("failure.artifacts stage=sportsnet_team json=%s screenshot=%s", artifacts.get("json"), artifacts.get("screenshot"))
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    logger.info("endpoint.sportsnet_team.done found=%s title=%r game=%r", found, title, game_label)
    return {"window_found": found, "browser_title": title, "signed_in": True, "game": game_label}

@app.post("/kodi")
def kodi_automation():
    logger.info("endpoint.kodi.start")
    try:
        found = _launch_kodi()
    except Exception as e:
        logger.exception("endpoint.kodi.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Kodi: {e}"})

    logger.info("endpoint.kodi.done found=%s", found)
    return {"window_found": found}

@app.post("/close-all")
def close_all():
    logger.info("endpoint.close_all.start")
    try:
        _close_all_windows()
    except Exception as e:
        logger.exception("endpoint.close_all.failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to close all windows: {e}"})
    logger.info("endpoint.close_all.done")
    return {"status": "success"}


@app.get("/debug/screenshot")
def debug_screenshot(label: str = "manual"):
    """Capture the current desktop to logs/screenshots for visual verification."""
    logger.info("endpoint.debug_screenshot.start label=%r", label)
    try:
        info = get_foreground_window_info()
        artifacts = _capture_screen(
            "debug", label, {"foreground": info}, force=True
        )
        return {"foreground": info, **artifacts}
    except Exception as e:
        logger.exception("endpoint.debug_screenshot.failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to capture screenshot: {e}"})


@app.get("/debug/state")
def debug_state():
    """Return window/process/CDP diagnostics for Stage 0/1 debugging."""
    logger.info("endpoint.debug_state.start")
    try:
        data = get_diagnostics()
    except Exception as e:
        logger.exception("endpoint.debug_state.failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to collect diagnostics: {e}"})
    logger.info(
        "endpoint.debug_state.done windows=%s processes=%s cdp_ok=%s",
        len(data.get("windows", [])),
        len(data.get("target_processes", [])),
        data.get("cdp", {}).get("ok"),
    )
    return data