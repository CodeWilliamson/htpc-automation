# Stage 0 & Stage 1 Spike Runbook

Run these on the Windows 11 HTPC with the project's `.venv` active:

```bat
cd C:\path\to\htpc-automation
.venv\Scripts\activate
```

All commands below are intended to be run from the project root.

---

## Stage 0 — Baseline and Observability

### Server logs

Start the server as usual:

```bat
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Logs are written to both the console and:

```text
logs\htpc.log
```

Set `HTPC_LOG_DIR` to override the log directory.

Each request logs start/end/status/duration, foreground window changes around launches, process kill results, Playwright page URL/title at key stages, and failure artifact paths.

### Failure artifacts

When a Playwright flow fails, diagnostics are saved under:

```text
logs\failures\
```

Each failure gets:
- a `.png` screenshot
- a `.json` file with stage, error, traceback, URL, title, viewport, selector counts, and extra context (like `team`)

### Live diagnostics endpoint

With the server running:

```bat
curl http://127.0.0.1:8000/debug/state
```

Returns JSON with:
- current foreground window
- visible top-level windows (title, class, PID, exe, rect, minimized, monitor)
- target processes (`msedge.exe`, `kodi.exe`, `netflix.exe`, `applicationframehost.exe`)
- Edge CDP status (`http://127.0.0.1:9222/json/version`)

### Spike S0.1 — Baseline failure census

For each endpoint, run 10 trials from a known state:

```bat
curl -X POST http://127.0.0.1:8000/close-all
curl -X POST http://127.0.0.1:8000/netflix
```

Repeat for:
- `POST /kodi`
- `POST /sportsnet`
- `POST /sportsnet/{team}`
- `POST /rogers`
- `POST /close-all`

For each run, record:
- HTTP status and response body
- Did the app launch?
- Did it come to the foreground fullscreen?
- Which stage failed (launch / focus / sign-in / selector / video / fullscreen)?
- Relevant log lines or failure artifact path

Use `docs/spikes/stage-1-results.md` to record results.

### S0.2 — Logging check

Quick checks:
- Stop the server and start it again to confirm `logs\htpc.log` is created.
- Call `/debug/state` and confirm it returns JSON.
- Trigger a Playwright failure (for example, stop Edge/port access or use a temporary bad selector) and confirm `logs\failures\` gets `.png` + `.json`.

> Note: A bug was found during Stage 0: the `_launch_kodi` `EnumWindows` callback previously didn't return `True`, which could stop enumeration after the first top-level window. It now returns `True`, so Kodi window detection should work as originally intended. Note the baseline results with that in mind.

---

## Stage 1 Spikes

These scripts are standalone probes. They don't change production behavior. Use them to gather data before implementing Stage 1 in `app/main.py`.

### S1.1 + S1.5 — Window inventory and focus behavior

Take a snapshot of current windows:

```bat
python spikes\spike_window_inventory.py
```

Watch changes while you launch apps from another terminal or manually:

```bat
python spikes\spike_window_inventory.py --watch 20 --interval 0.5
```

In another terminal, trigger apps one at a time:

```bat
curl -X POST http://127.0.0.1:8000/netflix
curl -X POST http://127.0.0.1:8000/kodi
curl -X POST http://127.0.0.1:8000/sportsnet
curl -X POST http://127.0.0.1:8000/rogers
```

Useful filters:

```bat
python spikes\spike_window_inventory.py --title kodi
python spikes\spike_window_inventory.py --exe msedge
python spikes\spike_window_inventory.py --include-untitled --json
```

For each app, record:
- top-level window title/class
- executable name and PID
- whether the window is visible/minimized/foreground
- window class/exe for UWP (Netflix)
- whether multiple windows match the same title/exe filter

This tells us what deterministic identifiers to use instead of taskbar image matching.

### S1.2 + S1.5 — Activation helper test

Launch a target app first (e.g. Kodi), then inspect/activate it:

```bat
python spikes\spike_activate_window.py --title kodi --iterations 10 --scenario all --method auto
```

Other targets:

```bat
python spikes\spike_activate_window.py --title sportsnet --iterations 10 --scenario all --method auto
python spikes\spike_activate_window.py --title rogers --iterations 10 --scenario all --method auto
python spikes\spike_activate_window.py --title netflix --iterations 10 --scenario all --method auto
```

If more than one window matches, note the candidates printed by the script and use `--hwnd 0x...` to target a specific one.

To compare methods:

```bat
python spikes\spike_activate_window.py --title kodi --iterations 5 --scenario behind --method setforeground
python spikes\spike_activate_window.py --title kodi --iterations 5 --scenario behind --method alt
python spikes\spike_activate_window.py --title kodi --iterations 5 --scenario behind --method attach
python spikes\spike_activate_window.py --title kodi --iterations 5 --scenario behind --method switch
```

Scenarios tested:
- `foreground`: target is already foreground; activation must not minimize/toggle it.
- `minimized`: target is minimized; activation must restore and foreground it.
- `behind`: a separate-process distractor window holds foreground; activation must bring target forward.

Save detailed results:

```bat
python spikes\spike_activate_window.py --title kodi --iterations 10 --json-output docs\spikes\kodi-activation.json
```

Also record whether `rect_changed=True` occurs. For fullscreen apps, note if activation changes the window rect or drops fullscreen.

### S1.3 — DPI / scaling comparison

Run all three DPI modes in child processes:

```bat
python spikes\spike_dpi.py --compare
```

Inspect a specific app window too:

```bat
python spikes\spike_dpi.py --compare --window-title kodi
python spikes\spike_dpi.py --compare --window-title sportsnet
```

Record:
- `awareness.label` for current/aware/unaware modes
- `pyautogui_size` vs `screenshot_size` vs `win32_primary` / `win32_virtual`
- `dpi_for_system` and `window_dpi`
- whether coordinates/sizes disagree in unaware mode

### S1.4 — Netflix UWP window/process inspection

With the server stopped (or just don't trigger automation at the same time):

```bat
python spikes\spike_netflix_window.py --launch
```

Then optionally test closing via `WM_CLOSE`:

```bat
python spikes\spike_netflix_window.py --launch --close-test
```

Or inspect if already running:

```bat
python spikes\spike_netflix_window.py --json
```

Record:
- top-level window title/class/PID/exe
- child window tree (classes, titles, PIDs, rects)
- matching processes (`Netflix.exe`, `ApplicationFrameHost.exe`)
- whether `WM_CLOSE` closes the UWP window/process cleanly or leaves a suspended process/window

---

## What to Bring Back

After running these, fill in `docs/spikes/stage-1-results.md` with:
1. Baseline success/failure classification.
2. Window identifiers per app (title/class/exe/PID patterns).
3. Activation results by app and scenario/method, including rect/fullscreen changes.
4. DPI comparison findings.
5. Netflix UWP window/process/close findings.
6. Any surprises or additional open questions.

These results drive the Stage 1 implementation (Win32 window activation helpers) and Stage 2+ decisions.
