import win32file
import win32com.client
import win32gui
from fastapi import FastAPI
from fastapi.responses import JSONResponse
import subprocess
import sys
import os
import pyautogui
import time
import pyscreeze

from app.artifacts import capture_failure_artifacts
from app.diagnostics import get_diagnostics, get_foreground_window_info
from app.logging_setup import configure_logging

pyautogui.FAILSAFE = False  # Disable the fail-safe feature to allow clicking corners
app = FastAPI()
logger = configure_logging()


@app.middleware("http")
async def _log_requests(request, call_next):
    start = time.monotonic()
    client = request.client.host if request.client else "-"
    logger.info(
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
            logger.info(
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
            logger.info("foreground stage=%s none", stage)
    except Exception as exc:
        logger.info("foreground stage=%s unavailable error=%s", stage, exc)


def _log_page_state(stage: str, page) -> None:
    """Log current Playwright page URL/title, best effort."""
    if page is None:
        logger.info("page.state stage=%s page=none", stage)
        return
    try:
        url = page.url
    except Exception as exc:
        url = f"<unavailable: {exc}>"
    try:
        title = page.title()
    except Exception as exc:
        title = f"<unavailable: {exc}>"
    logger.info("page.state stage=%s url=%s title=%r", stage, url, title)


@app.get("/")
def read_root():
    return {"message": "Hello from windows UI automation on family room tv"}

def _close_all_windows():
    """Close all open windows by sending Alt+F4 to each one."""
   # close edge, kodi and netflix
    logger.info("app.close_all.start")
    _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    logger.info("app.close_all.done")

def _launch_netflix():
    """Launch start app for Netflix and wait for its window to appear."""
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
    found = _click_taskbar_icon('app/icons/netflix_icon.png', timeout=10.0)
    logger.info("app.launch stage=netflix.done found=%s", found)
    _log_foreground("netflix.after_launch")
    return found

def _launch_kodi():
    """Example of launching Kodi and waiting for its main window to appear."""
    logger.info("app.launch stage=kodi.start")
    _log_foreground("kodi.before_launch")
    # First, kill any existing msedge.exe to avoid confusion with taskbar icons
    _kill_processes_by_name(["msedge.exe"])
    KODI_EXE = r"C:\Program Files\Kodi\kodi.exe"
    try:
        process = subprocess.Popen([KODI_EXE])
        logger.info("app.launch stage=kodi.process_started pid=%s", process.pid)
    except Exception:
        logger.exception("app.launch stage=kodi.process_failed exe=%s", KODI_EXE)
        raise
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        def enum_callback(hwnd, results):
            try:
                if win32gui.IsWindowVisible(hwnd) and "kodi" in win32gui.GetWindowText(hwnd).lower():
                    results.append(hwnd)
            except Exception:
                pass
            return True
        windows = []
        win32gui.EnumWindows(enum_callback, windows)
        if windows:
            logger.info("app.launch stage=kodi.window_found hwnd=%s", windows[0])
            # check to see if window is already in foreground
            if windows[0] == win32gui.GetForegroundWindow():
                logger.info("app.launch stage=kodi.already_foreground hwnd=%s", windows[0])
                _log_foreground("kodi.already_foreground")
                return True
            
            found = _click_taskbar_icon('app/icons/kodi_icon.png', timeout=10.0)
            logger.info("app.launch stage=kodi.taskbar_click_done found=%s", found)
            _log_foreground("kodi.after_launch")
            return found
            # can i debug what is seen in the taskbar region by saving a screenshot of it?
            #taskbar_screenshot = pyautogui.screenshot(region=(0, pyautogui.size().height - 80, int(pyautogui.size().width / 2), 80))
            #taskbar_screenshot.save("taskbar_debug.png")
        time.sleep(0.5)
    logger.warning("app.launch stage=kodi.window_not_found timeout=10s")
    _log_foreground("kodi.after_timeout")
    return False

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

def _click_taskbar_icon(icon_path: str, timeout: float = 10.0) -> bool:
    """Look for the given icon on the taskbar and click it.
    icon_path: file path to the icon image to search for.
    Returns True if the icon was found and clicked."""
    screen_w, screen_h = pyautogui.size()
    taskbar_h = 80
    deadline = time.monotonic() + timeout
    logger.info(
        "taskbar.find.start icon=%s screen=%sx%s region_h=%s timeout=%.1fs",
        icon_path,
        screen_w,
        screen_h,
        taskbar_h,
        timeout,
    )
    pyautogui.moveTo(0, screen_h, 0.5)
    while time.monotonic() < deadline:
        # move mouse to bottom left of screen to show hidden taskbar
        # time.sleep(0.5)
        # print(f"[_click_taskbar_icon] Searching for icon: {icon_path}")
        # taskbar_screenshot = pyautogui.screenshot(region=(0, screen_h - taskbar_h, screen_w, taskbar_h))
        # taskbar_screenshot.save("taskbar_debug.png")
        try:
            location = pyautogui.locateOnScreen(icon_path, region=(0, screen_h - taskbar_h, screen_w, taskbar_h), confidence=0.8)
        except Exception:
            logger.exception("taskbar.find.error icon=%s", icon_path)
            raise
        if location:
            # print(f"[_click_taskbar_icon] Icon found at location: {location}")
            cx, cy = pyautogui.center(location)
            logger.info(
                "taskbar.find.found icon=%s x=%s y=%s location=%s",
                icon_path,
                cx,
                cy,
                location,
            )
            pyautogui.click(cx, cy)
            # pyautogui.moveTo(pyautogui.size().width - 10, pyautogui.size().height - 10, 1)  # Move away to avoid hover effects
            return True
        time.sleep(0.1)

    logger.warning("taskbar.find.not_found icon=%s timeout=%.1fs", icon_path, timeout)
    return False

def _launch_edge_window(app_id: str, app_url: str, window_title_keyword: str, taskbar_icon: str) -> bool:
    """Kill any existing msedge, then find or launch an Edge app window.
    Returns True if an existing window was found, False if a new one was launched."""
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

    #move mouse cursor to bottom left of screen to show hidden taskbar
    # pyautogui.moveTo(0, pyautogui.size().height, 0.5)
    # time.sleep(0.5)
    # Snapshot the taskbar before launch so we can detect the new button by diff
    #before_screenshot = pyautogui.screenshot()

    EDGE_EXE = r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
    edge_args = [
        '--remote-debugging-port=9222',
        '--start-maximized',
        '--profile-directory=Default',
        f'--app-id={app_id}',
        f'--app-url={app_url}',
        '--app-launch-source=4',
    ]
    try:
        process = subprocess.Popen([EDGE_EXE] + edge_args)
        logger.info("app.launch stage=edge.process_started pid=%s", process.pid)
    except Exception:
        logger.exception("app.launch stage=edge.process_failed exe=%s", EDGE_EXE)
        raise

    # Capture before screenshot was taken just before launching — diff to find new taskbar button
    time.sleep(0.5)
    clicked = _click_taskbar_icon(taskbar_icon, timeout=10.0)
    logger.info("app.launch stage=edge.taskbar_click_done clicked=%s", clicked)
    _log_foreground("edge.after_launch")
    # _click_new_taskbar_button(before_screenshot, timeout=10.0)
    return False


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
        logger.info("process.kill.start name=%s", name)
        try:
            completed = subprocess.run(
                ["taskkill", "/F", "/IM", name],
                shell=True,
                check=True,
                capture_output=True,
                text=True,
            )
            logger.info(
                "process.kill.ok name=%s returncode=%s",
                name,
                completed.returncode,
            )
        except subprocess.CalledProcessError as e:
            logger.warning(
                "process.kill.failed name=%s returncode=%s stderr=%r",
                name,
                e.returncode,
                (e.stderr or "").strip(),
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
            app_id="lmededjlgacbieknclhjdlppjnkjaokh",
            app_url="https://watch.sportsnet.ca/?shell=1",
            window_title_keyword="sportsnet",
            taskbar_icon='app/icons/sportsnet_icon.png')
    except Exception as e:
        logger.exception("endpoint.sportsnet.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            logger.info("playwright.connect stage=sportsnet")
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                logger.error("playwright.no_pages stage=sportsnet")
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            _log_page_state("sportsnet.connected", page)
            title = page.title()
            logger.info("browser.title stage=sportsnet title=%r", title)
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
            app_id="madbkaifpnflfdmifjkomecjmjcmphmk",
            app_url="https://rogersxfinitystream.rogers.com/",
            window_title_keyword="rogers",
            taskbar_icon='app/icons/rogers_icon.png')
    except Exception as e:
        logger.exception("endpoint.rogers.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            logger.info("playwright.connect stage=rogers")
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                logger.error("playwright.no_pages stage=rogers")
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            _log_page_state("rogers.connected", page)
            title = page.title()
            logger.info("browser.title stage=rogers title=%r", title)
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
            app_id="lmededjlgacbieknclhjdlppjnkjaokh",
            app_url="https://watch.sportsnet.ca/?shell=1",
            window_title_keyword="sportsnet",
            taskbar_icon='app/icons/sportsnet_icon.png')
    except Exception as e:
        logger.exception("endpoint.sportsnet_team.launch_failed error=%s", e)
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    page = None
    try:
        with sync_playwright() as p:
            logger.info("playwright.connect stage=sportsnet_team")
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                logger.error("playwright.no_pages stage=sportsnet_team")
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            _log_page_state("sportsnet_team.connected", page)
            title = page.title()
            logger.info("browser.title stage=sportsnet_team title=%r", title)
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