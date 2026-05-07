import traceback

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
pyautogui.FAILSAFE = False  # Disable the fail-safe feature to allow clicking corners
app = FastAPI()


@app.get("/")
def read_root():
    return {"message": "Hello from windows UI automation on family room tv"}

def _close_all_windows():
    """Close all open windows by sending Alt+F4 to each one."""
   # close edge, kodi and netflix
    _kill_processes_by_name(["msedge.exe", "kodi.exe"])

def _launch_netflix():
    """Launch start app for Netflix and wait for its window to appear."""
    app_id = "4DF9E0F8.Netflix_mcm4njqhnhss8!Netflix.App"
    # launch windows start tile app
    subprocess.run([
        "explorer.exe",
        f"shell:appsFolder\\{app_id}"
    ])
    return _click_taskbar_icon('app/icons/netflix_icon.png', timeout=10.0)

def _launch_kodi():
    """Example of launching Kodi and waiting for its main window to appear."""
    # First, kill any existing msedge.exe to avoid confusion with taskbar icons
    _kill_processes_by_name(["msedge.exe"])
    KODI_EXE = r"C:\Program Files\Kodi\kodi.exe"
    subprocess.Popen([KODI_EXE])
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        def enum_callback(hwnd, results):
            if win32gui.IsWindowVisible(hwnd) and "kodi" in win32gui.GetWindowText(hwnd).lower():
                results.append(hwnd)
        windows = []
        win32gui.EnumWindows(enum_callback, windows)
        if windows:
            print(f"Kodi window found: {windows[0]}")
            # check to see if window is already in foreground
            if windows[0] == win32gui.GetForegroundWindow():
                return True
            
            return _click_taskbar_icon('app/icons/kodi_icon.png', timeout=10.0)
            # can i debug what is seen in the taskbar region by saving a screenshot of it?
            #taskbar_screenshot = pyautogui.screenshot(region=(0, pyautogui.size().height - 80, int(pyautogui.size().width / 2), 80))
            #taskbar_screenshot.save("taskbar_debug.png")
        time.sleep(0.5)
    print("Kodi window not found within timeout")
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
            print(f"[_click_new_taskbar_button] Change detected at ({cx}, {cy}), bbox={bbox}")
            pyautogui.click(cx, cy)
            # pyautogui.moveTo(pyautogui.size().width - 10, pyautogui.size().height - 10, 1)  # Move away to avoid hover effects
            return True

        time.sleep(0.3)

    print("[_click_new_taskbar_button] No taskbar change detected within timeout")
    return False

def _click_taskbar_icon(icon_path: str, timeout: float = 10.0) -> bool:
    """Look for the given icon on the taskbar and click it.
    icon_path: file path to the icon image to search for.
    Returns True if the icon was found and clicked."""
    screen_w, screen_h = pyautogui.size()
    taskbar_h = 80
    deadline = time.monotonic() + timeout
    pyautogui.moveTo(0, screen_h, 0.5)
    while time.monotonic() < deadline:
        # move mouse to bottom left of screen to show hidden taskbar
        # time.sleep(0.5)
        # print(f"[_click_taskbar_icon] Searching for icon: {icon_path}")
        # taskbar_screenshot = pyautogui.screenshot(region=(0, screen_h - taskbar_h, screen_w, taskbar_h))
        # taskbar_screenshot.save("taskbar_debug.png")
        location = pyautogui.locateOnScreen(icon_path, region=(0, screen_h - taskbar_h, screen_w, taskbar_h), confidence=0.8)
        if location:
            # print(f"[_click_taskbar_icon] Icon found at location: {location}")
            cx, cy = pyautogui.center(location)
            print(f"[_click_taskbar_icon] Found icon at ({cx}, {cy}), location={location}")
            pyautogui.click(cx, cy)
            # pyautogui.moveTo(pyautogui.size().width - 10, pyautogui.size().height - 10, 1)  # Move away to avoid hover effects
            return True
        time.sleep(0.1)

    print(f"[_click_taskbar_icon] Icon not found within timeout: {icon_path}")
    return False

def _launch_edge_window(app_id: str, app_url: str, window_title_keyword: str, taskbar_icon: str) -> bool:
    """Kill any existing msedge, then find or launch an Edge app window.
    Returns True if an existing window was found, False if a new one was launched."""
    try:
        _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    except Exception as e:
        print(f"Failed to kill existing processes: {e}")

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
    subprocess.Popen([EDGE_EXE] + edge_args)

    # Capture before screenshot was taken just before launching — diff to find new taskbar button
    time.sleep(0.5)
    _click_taskbar_icon(taskbar_icon, timeout=10.0)
    # _click_new_taskbar_button(before_screenshot, timeout=10.0)
    return False


def _sign_in(page):
    """Perform the full sign-in flow on the given Playwright page.
    Skips if already signed in. Raises if any step fails."""
    try:
        page.locator("button.profile-icon").wait_for(state="visible", timeout=3000)
        return  # Already signed in
    except Exception:
        pass  # Not signed in, proceed

    sign_in = page.locator("a.btn-sign-in")
    sign_in.wait_for(state="visible", timeout=10000)
    sign_in.click()

    tv_provider = page.locator('p[dir="auto"]', has_text="Sign in through your TV provider account")
    tv_provider.wait_for(state="visible", timeout=10000)
    tv_provider.click()

    rogers = page.locator('a[aria-label="Rogers"]')
    rogers.wait_for(state="visible", timeout=10000)
    rogers.click()

    page.locator('#UserName').wait_for(state="visible", timeout=15000)
    page.locator('#UserName').fill(os.environ["ROGERS_USERNAME"])
    page.locator('#UserPassword').fill(os.environ["ROGERS_PASSWORD"])
    page.locator('#Login').click()

def _kill_processes_by_name(process_names):
    """Kill all processes matching any of the given names."""
    for name in process_names:
        try:
            subprocess.run(["taskkill", "/F", "/IM", name], shell=True, check=True)
        except Exception as e:
            print(f"Failed to kill process {name}: {e}")

@app.post("/netflix")
def netflix_automation():
    try:
        # first, ensure edge and kodi processes are killed to free up resources and avoid confusion with taskbar icons
        _kill_processes_by_name(["msedge.exe", "kodi.exe"])
    except Exception as e:
        print(f"Failed to kill existing processes: {e}")

    try:
        found = _launch_netflix()
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Netflix: {e}"})

    return {"window_found": found}

@app.post("/sportsnet")
def sportsnet_automation():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id="lmededjlgacbieknclhjdlppjnkjaokh",
            app_url="https://watch.sportsnet.ca/?shell=1",
            window_title_keyword="sportsnet",
            taskbar_icon='app/icons/sportsnet_icon.png')
    except Exception as e:
        print(f"Failed to launch Edge: {e}")
        # print stack trace

        traceback.print_exc()

        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            title = page.title()
            _sign_in(page)
    except Exception as e:
        print(f"Playwright error: {e}")
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    return {"window_found": found, "browser_title": title, "signed_in": True}

@app.post("/rogers")
def rogers_automation():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id="madbkaifpnflfdmifjkomecjmjcmphmk",
            app_url="https://rogersxfinitystream.rogers.com/",
            window_title_keyword="rogers",
            taskbar_icon='app/icons/rogers_icon.png')
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            title = page.title()
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    return {"window_found": found, "browser_title": title, "signed_in": True}


@app.post("/sportsnet/{team}")
def sportsnet_team(team: str):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        return JSONResponse(status_code=500, content={"error": f"Missing dependency: {e}"})

    try:
        found = _launch_edge_window(
            app_id="lmededjlgacbieknclhjdlppjnkjaokh",
            app_url="https://watch.sportsnet.ca/?shell=1",
            window_title_keyword="sportsnet",
            taskbar_icon='app/icons/sportsnet_icon.png')
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Edge: {e}"})

    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page = context.pages[0] if context.pages else None

            if page is None:
                return JSONResponse(status_code=500, content={"error": "No pages found in browser context"})

            title = page.title()
            _sign_in(page)

            # Find a  game in the event list and click it
            game_link = page.locator(f'ul[role="list"] a.event-packshot-item[aria-label*="{team}" i]').first
            game_link.wait_for(state="visible", timeout=5000)
            game_label = game_link.get_attribute("aria-label")
            game_link.click()

            watch_live = page.locator('a.cta-btn span:text-matches("Watch Live|Watch Channel")').first
            watch_live.wait_for(state="visible", timeout=5000)
            watch_live.click()

            video = page.locator('video')
            video.wait_for(state="attached", timeout=15000)
            video.hover()

            fullscreen = page.locator('button[aria-label="Full Screen"]')
            fullscreen.wait_for(state="visible", timeout=10000)
            fullscreen.click()
            # fullscreen.click()
            # pyautogui.moveTo(pyautogui.size().width - 110, pyautogui.size().height - 40, 1)
            time.sleep(0.2)
            # pyautogui.click()  # Click to dismiss any hover overlays
            # send F11
            pyautogui.press("f11")
            pyautogui.moveTo(pyautogui.size().width, pyautogui.size().height - 200, 0.25)  # Move away to avoid hover effects
            
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Playwright error: {e}"})

    return {"window_found": found, "browser_title": title, "signed_in": True, "game": game_label}

@app.post("/kodi")
def kodi_automation():
    try:
        found = _launch_kodi()
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to launch Kodi: {e}"})

    return {"window_found": found}

@app.post("/close-all")
def close_all():
    try:
        _close_all_windows()
    except Exception as e:
        return JSONResponse(status_code=500, content={"error": f"Failed to close all windows: {e}"})
    return {"status": "success"}