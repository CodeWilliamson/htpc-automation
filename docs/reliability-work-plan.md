# HTPC Automation Reliability Work Plan

## Objective

Improve the success rate of launching and controlling Netflix, Kodi, Sportsnet, and Rogers on the Windows 11 HTPC, including full-screen playback and quick switching between apps.

The main focus areas are:

1. Replacing fragile taskbar screenshot clicking with deterministic window activation.
2. Making process cleanup and app switching predictable.
3. Making Edge remote debugging (`--remote-debugging-port`) launch reliably and selecting the correct page.
4. Replacing fixed sleeps and optimistic UI actions with verified state transitions.
5. Serializing requests, improving diagnostics, and making startup/dependencies reproducible.

> These changes target Windows-only behavior and should be validated on the actual HTPC display setup. Each stage includes spikes to answer open questions before changing production behavior.

---

## Test Environment Matrix

Run spikes and acceptance tests against the configurations that matter. Record the exact config for each result.

| Dimension | Values to test |
|---|---|
| Display / scaling | 1080p @ 100%, 4K @ 150%/200%/300%, or whatever the HTPC uses |
| Taskbar | Auto-hide on/off, tablet mode on/off |
| Monitors | Primary only, multi-monitor (note which monitor has taskbar) |
| App startup | Cold boot, warm start |
| App state | Not running, already open, minimized, behind another window |
| Auth | Signed in, signed out, expired session |
| Request pattern | Single request, rapid switching, two simultaneous requests |
| Edge | Current Edge version, fresh profile, existing profile |
| Input | Air mouse + any remote/phone client that calls the API |

---

## Stage 0 — Baseline and Observability

**Goal:** Understand which step actually fails before changing behavior.

### Changes

- Add structured logging with timestamps and stage names:
  - request start/end and duration
  - which app is being launched
  - current foreground window (title, class, PID)
  - Playwright page URL/title
  - which step failed
  - process kill/launch return codes
- Replace scattered `print`/single `traceback.print_exc()` calls with consistent exception logging.
- Add a failure artifact helper for Playwright flows:
  - screenshot of the current page
  - current URL/title
  - relevant selector match counts
  - save to a local `logs/` directory with a timestamp
- Add a temporary/local diagnostic endpoint or script to report:
  - foreground window
  - visible top-level windows
  - running target processes
  - Edge CDP endpoint status (`http://127.0.0.1:9222/json/version`)
- Keep existing API response shapes for now unless a field is additive.

### Spikes

- **S0.1 — Failure census:** Run each endpoint 10 times and classify failures into launch, focus/window, sign-in, selector, video, or fullscreen. Establish a baseline success rate.
- **S0.2 — Logging check:** Trigger a known failure (e.g. stop the server without credentials or rename an icon path) and confirm the log contains enough detail to diagnose it.
- **S0.3 — Console/startup logging:** Verify logs are captured when launching via `start.bat` or the eventual startup method.

### Acceptance Criteria

- [ ] A failed run produces a log with the failing stage, timing, and relevant window/page state.
- [ ] Baseline success rates are recorded for each endpoint in the target environment.
- [ ] No production behavior has changed yet.

---

## Stage 1 — Deterministic Window Activation (Win32)

**Goal:** Stop relying on taskbar screenshot matching as the primary way to focus apps.

### Changes

- Add Win32 helpers, for example in a small `win_utils.py` or within `app/main.py`:
  - enumerate visible top-level windows with title, class, PID, executable name, and rect
  - find a target window by process/title/class criteria
  - check whether the target window is already foreground
  - activate a window with `ShowWindow(SW_RESTORE)` + `SetForegroundWindow`
  - fallback activation if Windows foreground lock rejects `SetForegroundWindow` (e.g. `AttachThreadInput`, `BringWindowToTop`, `SwitchToThisWindow`, simulated Alt key)
  - optionally maximize/move window to the correct monitor
- Set DPI awareness at process startup before any GUI/screenshot calls:

  ```python
  import ctypes
  ctypes.windll.shcore.SetProcessDpiAwareness(2)
  ```

- Update `_launch_netflix`, `_launch_kodi`, and `_launch_edge_window` so that:
  - they wait for the app window to exist
  - they skip activation if it is already foreground
  - they use the Win32 activation helper
  - taskbar image clicking is only a last-resort fallback (if kept)
- Use `page.bring_to_front()` for Edge pages where possible.
- Move the cursor away from the taskbar after any fallback click.
- Remove/fix the off-screen coordinate usage (`pyautogui.moveTo(0, screen_h, ...)` should use valid screen bounds).
- Defer removing `pyautogui`/OpenCV until spikes prove the fallback is unnecessary.

### Spikes

- **S1.1 — Window inventory:** During/after launching each app (Netflix, Kodi, Sportsnet, Rogers), print all visible top-level windows with title, class, PID, executable, rect, visible/iconic state, and foreground state. Identify reliable identifiers for each app.
- **S1.2 — Activation test:** Compare the old taskbar-click method against the Win32 activation helper across:
  - app already foreground
  - app minimized
  - app behind another window
  - app fullscreen
  - tablet mode with auto-hide taskbar
- **S1.3 — DPI/scaling test:** At the HTPC's real scaling settings, compare Win32 rects, `pyautogui.size()`, and screenshot pixel coordinates with and without DPI awareness. Confirm whether image matching can ever be trustworthy.
- **S1.4 — Netflix UWP inspection:** Determine which window/process represents the Netflix app, how to activate/maximize it, and whether closing it requires special handling.
- **S1.5 — Foreground lock test:** Check whether `SetForegroundWindow` succeeds reliably on this machine; if not, test fallback activation methods.

### Acceptance Criteria

- [ ] Each app's target window can be identified deterministically by process/title/class.
- [ ] Activating an already-foreground app does not minimize or toggle it away.
- [ ] Activation brings the target app foreground in automated repeated tests.
- [ ] Happy path works without taskbar screenshots on tablet mode + auto-hide taskbar and the HTPC's display scaling.
- [ ] Findings are written down for each app.

---

## Stage 2 — Process Lifecycle and Clean Switching

**Goal:** Eliminate races and leftover apps when switching between media apps.

### Changes

- Replace `_kill_processes_by_name` behavior:
  - remove `shell=True`
  - do not treat “process not found” as an exception
  - inspect return codes and log meaningful failures
  - wait briefly until processes actually exit
  - consider `/T` for process trees
- Define an app registry/config describing:
  - process names
  - window identifiers
  - executable paths
  - Edge app IDs / URLs
  - expected window titles/keywords
- Update `_close_all_windows` and app switches so Netflix is also closed, not only Edge and Kodi.
- Prefer graceful close first, then force kill as fallback (test whether apps behave better with this).
- Ensure process cleanup completes before launching the next app, avoiding Edge handing off to a still-terminating process.

### Spikes

- **S2.1 — Kill timing:** Measure `taskkill` return codes and how long Edge, Kodi, and Netflix processes take to actually disappear. Determine the wait/timeout needed.
- **S2.2 — Graceful vs forced close:** Test `WM_CLOSE`/non-force kill vs `/F` for each app. Note side effects (Edge session restore, Kodi state, Netflix behavior).
- **S2.3 — Netflix process/close test:** Identify the Netflix process/window and confirm the safest way to close it without killing unrelated UWP apps.
- **S2.4 — Rapid switching loop:** Run `Netflix → Kodi → Sportsnet → Rogers → close-all` repeatedly and record leftover processes, lingering windows, and failures.

### Acceptance Criteria

- [ ] No target app processes remain after `/close-all` within the agreed timeout.
- [ ] Rapid switching between all apps does not leave wrong windows, stale Edge processes, or port conflicts.
- [ ] Process cleanup errors are logged with exit codes.
- [ ] Netflix is included in cleanup and switching behavior.

---

## Stage 3 — Edge Launch and CDP Reliability

**Goal:** Edge always opens the intended app window, exposes CDP reliably, and selects the right page.

### Changes

- Use a dedicated persistent Edge user-data directory, for example:

  ```text
  --user-data-dir=C:\HTPC\edge-profile
  --profile-directory=Default
  ```

  This matters because modern Chromium/Edge (136+) can ignore remote debugging switches with the default user-data directory.
- Decide and standardize launch arguments:
  - only one of `--app-id=<id>` or `--app=<url>` per site as appropriate
  - `--remote-debugging-port=9222` (or a chosen/configurable port)
  - `--no-first-run`
  - `--no-default-browser-check`
  - `--disable-background-mode`
  - `--disable-features=msEdgeStartupBoost`
  - fullscreen/maximized preference (`--start-maximized` vs `--start-fullscreen`)
- Validate the Edge executable path (configurable/known locations/`shutil.which`).
- Wait for CDP readiness by polling `http://127.0.0.1:9222/json/version` with a timeout before calling `connect_over_cdp`.
- Retry `connect_over_cdp` if needed.
- Select the correct Playwright page by matching URL/title instead of blindly using `context.pages[0]`.
- Wait for the page to load, then call `page.bring_to_front()` and verify foreground state.
- Make `_launch_edge_window` return meaningful success/failure instead of always returning `False`; use `window_title_keyword`.
- Add clear diagnostics for early Edge exit, port already in use, or CDP timeout.

### Spikes

- **S3.1 — Launch argument matrix:** Compare:
  - `--app-id` vs `--app=<url>` vs current combination of `--app-id` + `--app-url`
  - default profile vs dedicated user-data-dir
  - with/without startup boost and background mode flags
  - `--start-maximized` vs `--start-fullscreen`
  Record which combination opens the correct app window and keeps CDP available on the current Edge version.
- **S3.2 — CDP timing/page list:** Poll `/json/version` and `/json/list` after launch; measure cold/warm readiness time; inspect page URLs/titles to define reliable page selection.
- **S3.3 — Profile persistence:** Verify Rogers/Sportsnet login persists in the dedicated profile across restarts. Document one-time manual setup if needed.
- **S3.4 — Port conflict:** Start Edge/the app while port 9222 is occupied and confirm the failure is detected and reported clearly; evaluate dynamic port via `DevToolsActivePort` if needed.
- **S3.5 — Fullscreen behavior:** Test how each Edge app window opens in tablet mode and compare launch flags, HTML video fullscreen, and Win32 maximize/fullscreen.

### Acceptance Criteria

- [ ] Cold and warm Edge launches reliably expose CDP within the timeout.
- [ ] The correct Sportsnet/Rogers page is found and brought to the foreground.
- [ ] No taskbar screenshot is needed to focus the Edge app.
- [ ] Profile/login persistence behavior is documented.
- [ ] Failures return a clear error identifying the failed stage.

---

## Stage 4 — Playwright Application Flows

**Goal:** Make sign-in and playback actions wait for real state changes and handle tabs/fullscreen robustly.

### Changes

- Rework `_sign_in` into an explicit, verified flow:
  - validate `ROGERS_USERNAME`/`ROGERS_PASSWORD` and return a clear configuration error if missing
  - wait for either the signed-in indicator or the sign-in link (longer timeout, e.g. 20–30s)
  - perform provider sign-in
  - after submitting login, wait for and verify the signed-in indicator or expected post-login state
  - return a verified signed-in boolean/state
  - handle MFA/captcha/timeout with a clear error rather than generic failure
- Apply real sign-in/auth verification to Rogers as well, or explicitly detect/report its auth state. Do not hardcode `"signed_in": True`.
- Sportsnet flow:
  - avoid interpolating `team` directly into a CSS selector; filter/sanitize safely
  - wait longer for event list after login
  - choose a visible matching live event rather than blindly `.first`
  - handle new tabs/popups after event and “Watch Live” clicks
  - wait for video readiness/playing state, not just `attached`
  - use robust/case-insensitive fullscreen locator
  - verify fullscreen (`document.fullscreenElement`) or video state
  - only send OS-level F11 after verifying the correct window is foreground; consider removing F11 in favor of launch/fullscreen behavior
- Keep cursor movement inside valid coordinates and away from controls.
- Add centralized timeout constants.
- Use failure artifacts from Stage 0 to debug any selector mismatch.

### Spikes

- **S4.1 — Selector discovery:** With Edge launched via CDP, dump counts/details for:
  - profile icon / sign-in link
  - TV provider / Rogers provider link
  - login fields/button
  - event list items and live indicators
  - “Watch Live”/“Watch Channel” buttons
  - video elements and fullscreen button
  Run both signed-out and signed-in states.
- **S4.2 — Auth timing test:** Measure page load and sign-in transition times cold/warm; test signed-in detection branch and post-login verification.
- **S4.3 — Tab/popup behavior:** Click event and Watch Live while logging `context.pages` before/after; determine whether new tabs/windows are created and where the video element lives.
- **S4.4 — Fullscreen spike:** Test fullscreen button click + verification, launch flag fullscreen, and F11 combinations. Confirm no toggle-off or wrong-window input; verify in tablet mode.
- **S4.5 — Team selection test:** Test several team names, no-match cases, multiple matches, and live-vs-upcoming ordering. Define desired behavior for no live game.
- **S4.6 — Rogers auth spike:** Inspect Rogers sign-in requirements and whether the Sportsnet flow applies; decide between automated sign-in vs persistent-profile + expiration detection.

### Acceptance Criteria

- [ ] Signed-in and signed-out flows are both verified; no false `signed_in: True`.
- [ ] Sportsnet event selection and Watch Live work across repeated runs and tab behavior is handled.
- [ ] Fullscreen is verified and remains active after automation finishes.
- [ ] Failures return stage-specific errors and useful diagnostics.
- [ ] Missing credentials produce a clear error message.

---

## Stage 5 — API Concurrency, Config, and Error Handling

**Goal:** Prevent overlapping GUI actions and make failures predictable for the controlling client.

### Changes

- Add a global automation lock (e.g. `threading.Lock`) around endpoints that touch processes/windows/browser so requests serialize.
- Decide behavior when another request is running (wait with timeout vs return 409/429).
- Centralize configuration:
  - env var validation at startup or first use
  - app paths, app IDs, URLs, profile directory, log directory, timeouts
- Refactor duplicated Edge/CDP setup into a shared helper.
- Return consistent, accurate status fields:
  - `window_found` / `foreground`
  - `signed_in`
  - `stage`/`error` on failure
- Ensure every endpoint logs tracebacks consistently and returns appropriate status codes.
- Review API exposure:
  - `0.0.0.0` allows LAN access with no authentication
  - decide whether to bind localhost, restrict via firewall, or add a simple token

### Spikes

- **S5.1 — Concurrency reproduction:** Fire two automation requests simultaneously against current code; record conflicts/cross-kills. Repeat with a lock and verify serialization.
- **S5.2 — Lock timeout test:** Hold the lock and send another request; decide whether clients should wait, time out, or receive a conflict response.
- **S5.3 — Misconfiguration tests:** Missing env vars, invalid Edge/Kodi paths, port 9222 occupied; confirm clear messages.
- **S5.4 — Remote control access check:** Confirm the intended phone/remote client can reach the server under each binding/auth option.

### Acceptance Criteria

- [ ] Simultaneous requests never interleave GUI/process actions.
- [ ] Configuration errors are clear and fast.
- [ ] Responses accurately reflect success/failure stage.
- [ ] Access method is intentionally chosen and documented.

---

## Stage 6 — Startup, Dependencies, and Cleanup

**Goal:** Make the server start reliably from any working directory and remove unnecessary moving parts.

### Changes

- Update `start.bat`:

  ```bat
  @echo off
  cd /d "%~dp0"
  ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
  ```

  - remove `--reload` for normal HTPC use
  - redirect logs to a file if desired
  - ensure it runs in the interactive logged-in desktop session (not a Session 0 service)
- Use absolute paths derived from `Path(__file__).resolve().parent` for icons, logs, and config.
- Align `.vscode/tasks.json` with the chosen startup command.
- Pin dependency versions in `requirements.txt` (or a lock file) and create a clean test environment.
- Remove dead code and unused imports/parameters:
  - `_click_new_taskbar_button`
  - unused `win32com.client`, `win32file`, `sys`
  - taskbar/image dependencies if Stage 1 removes the fallback
- Update README with:
  - endpoints
  - required env vars
  - Edge profile setup
  - startup instructions
  - troubleshooting/log locations

### Spikes

- **S6.1 — Start from different locations:** Start via shortcut/Task Scheduler/different working directory; verify absolute paths and venv launcher work.
- **S6.2 — Clean install test:** Install pinned requirements in a fresh venv and run a smoke test.
- **S6.3 — No-reload check:** Confirm removing `--reload` does not affect GUI automation and reduces process churn.
- **S6.4 — Boot/logon startup:** If desired, verify automatic startup at logon in the interactive desktop session and test from the controlling device.

### Acceptance Criteria

- [ ] `start.bat` works regardless of current directory and uses the project venv.
- [ ] Server runs without `--reload` and logs are accessible.
- [ ] Clean environment install reproduces expected behavior with pinned deps.
- [ ] README and tasks reflect actual behavior.
- [ ] Unused code/dependencies are removed without breaking fallback behavior.

---

## Stage 7 — Acceptance, Soak, and Rollout

**Goal:** Prove the changes work repeatedly on the real HTPC and roll them out safely.

### Test Plan

- For each endpoint, run from `/close-all`:
  - 10 cold/warm launches
  - 10 repeated launches
- Rapid switching loop across all apps (20 cycles).
- Signed-out sign-in flow for Sportsnet (and Rogers if implemented).
- Repeat in target display/taskbar/tablet configuration.
- Test after monitor sleep/wake if applicable.
- Trigger representative failures (missing credentials, no live game, port conflict) and verify clean errors/logs.

### Metrics / Targets

Record before/after for each app:

- launch success rate
- foreground/focus success rate
- fullscreen success rate
- sign-in success rate
- time from request to ready/playback
- leftover processes/windows after switching and `/close-all`

Suggested acceptance gate:

- [ ] High and consistent first-try success rate in repeated runs (e.g. 19/20 or better per app in the real HTPC config).
- [ ] No wrong-window focus or unintended minimize events.
- [ ] No leftover processes/port conflicts after switching loops.
- [ ] Every failure logs the failing stage and artifacts.
- [ ] No regression in tablet mode/air-mouse usability.

### Rollout

- Commit one stage at a time with clear messages.
- Keep the taskbar-click fallback behind a flag or code path until Stage 7 proves the Win32 path is reliable.
- Record spike findings in `docs/spikes/` or in this plan before deleting throwaway scripts.
- Keep a known-good rollback commit/tag.

---

## Open Decisions

- Keep taskbar screenshot clicking as fallback, or remove `pyautogui`/OpenCV entirely?
- Use a dedicated Edge user-data directory (requires one-time profile/sign-in setup) vs default profile?
- For each site, launch as installed PWA (`--app-id`) or URL app window (`--app=<url>`)?
- Preferred fullscreen strategy: launch flag, HTML video fullscreen, Win32 window state, or a combination?
- Kill immediately vs graceful-close-then-kill for Edge/Kodi/Netflix?
- How should conflicting/concurrent requests behave (wait vs error)?
- Is LAN access required, and should the API have a token/firewall restriction?
- Should Rogers sign-in be automated or rely on persistent profile with expiration detection?

---

## Suggested Execution Order

1. **Stage 0** — add diagnostics and baseline.
2. **Stage 1 spikes → implementation** — biggest reliability win.
3. **Stage 2** — make switching/cleanup deterministic.
4. **Stage 3 spikes → implementation** — Edge/CDP reliability.
5. **Stage 4 spikes → implementation** — verified sign-in/playback flows.
6. **Stage 5** — concurrency/config/API hardening.
7. **Stage 6** — startup/dependencies/cleanup.
8. **Stage 7** — soak test and rollout.

Stages 1–4 are the core reliability work; Stages 5–6 prevent regressions and make future debugging much easier.
