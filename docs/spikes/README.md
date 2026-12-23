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

## Recommended flow: one command

The easiest way to run the Stage 1 spikes is the guided runner. It:
- runs the DPI comparison automatically
- snapshots current windows/processes/CDP
- detects Kodi / Netflix / Sportsnet / Rogers windows while ignoring terminals, Python, Explorer, and editors
- tests foreground / minimized / behind activation scenarios
- writes a Markdown summary and JSON report under `logs\spikes\`

### Kodi

```bat
python spikes\run_stage1_spikes.py --launch kodi --iterations 5
```

### Netflix

```bat
python spikes\run_stage1_spikes.py --launch netflix --iterations 5
```

### Sportsnet / Rogers

You do **not** need the app to be foreground when the script starts—the runner activates it for the tests. The easiest flow is to let the runner trigger the same server endpoint you normally use, so you never have to switch back to the command prompt after focusing the app:

```bat
python spikes\run_stage1_spikes.py --launch sportsnet --iterations 5
python spikes\run_stage1_spikes.py --launch rogers --iterations 5
```

> The server may currently return HTTP 500 because Edge remote debugging isn't working yet (see Stage 0 logs), but the Edge window still opens. The runner detects the window and continues testing anyway.

Alternative manual flow: open the app with your controller, then run the runner from the command prompt. It brings the app back to the foreground during setup:

```bat
python spikes\run_stage1_spikes.py --app sportsnet --iterations 5
python spikes\run_stage1_spikes.py --app rogers --iterations 5
```

If you want the target app to be foreground at the exact moment tests begin, add `--countdown 5` and Alt+Tab to the app during the countdown:

```bat
python spikes\run_stage1_spikes.py --app sportsnet --countdown 5
```

If the Edge window isn't recognized by title, the runner lists it under **Unclassified msedge.exe windows**. Test it with:

```bat
python spikes\run_stage1_spikes.py --app msedge-other --iterations 5
```

The runner prints the report paths at the end, e.g.:

```text
Saved full report: ...\logs\spikes\stage1-20261223-120000.json
Saved summary: ...\logs\spikes\stage1-20261223-120000.md
```

Share the `.md` summary (and `.json` if handy). Repeat once per app so we get activation data for all of them.

> Why `--app` instead of `--title kodi`: if you run `python spikes\spike_activate_window.py --title kodi` from a Command Prompt, the console window's own title contains the command line text `--title kodi` and can be mistaken for Kodi. The spike scripts now exclude console/helper windows and accept app presets. Make sure the target app is actually running before testing.

---

## Individual probes (optional)

### S1.1 — Window inventory

```bat
python spikes\spike_window_inventory.py
python spikes\spike_window_inventory.py --watch 20 --interval 0.5
```

While `--watch` is running, launch apps one at a time from another terminal/controller, e.g.:

```bat
curl -X POST http://127.0.0.1:8000/kodi
curl -X POST http://127.0.0.1:8000/netflix
curl -X POST http://127.0.0.1:8000/sportsnet
curl -X POST http://127.0.0.1:8000/rogers
```

Useful filters:

```bat
python spikes\spike_window_inventory.py --title kodi
python spikes\spike_window_inventory.py --exe msedge
python spikes\spike_window_inventory.py --include-untitled --json
```

### S1.2 + S1.5 — Activation helper test

App must be running first. Use app presets:

```bat
python spikes\spike_activate_window.py --app kodi --iterations 10 --scenario all --method auto
python spikes\spike_activate_window.py --app netflix --iterations 10 --scenario all --method auto
python spikes\spike_activate_window.py --app sportsnet --iterations 10 --scenario all --method auto
python spikes\spike_activate_window.py --app rogers --iterations 10 --scenario all --method auto
```

If multiple windows match, use `--hwnd 0x...` from the printed candidate list.

Compare methods explicitly:

```bat
python spikes\spike_activate_window.py --app kodi --iterations 5 --scenario behind --method setforeground
python spikes\spike_activate_window.py --app kodi --iterations 5 --scenario behind --method alt
python spikes\spike_activate_window.py --app kodi --iterations 5 --scenario behind --method attach
python spikes\spike_activate_window.py --app kodi --iterations 5 --scenario behind --method topmost
python spikes\spike_activate_window.py --app kodi --iterations 5 --scenario behind --method switch
```

Scenarios:
- `foreground`: target is already foreground; activation must not minimize/toggle it.
- `minimized`: target is minimized; activation must restore and foreground it.
- `behind`: a separate-process distractor window holds foreground; activation must bring target forward.

### S1.3 — DPI / scaling comparison

The guided runner does this automatically. To run it alone:

```bat
python spikes\spike_dpi.py --compare
python spikes\spike_dpi.py --compare --window-title kodi
```

### S1.4 — Netflix window/process inspection

The initial run showed Netflix is an Edge window (`msedge.exe`, title `Netflix`, class `Chrome_WidgetWin_1`), not a separate `Netflix.exe` process. To inspect again:

```bat
python spikes\spike_netflix_window.py --launch
python spikes\spike_netflix_window.py --launch --close-test
```

## Recommended flow: dedicated Edge profile (Stage 3)

Edge now launches with a dedicated persistent profile for remote debugging and
login persistence:

```text
<project>\edge-profile
```

Override with `HTPC_EDGE_USER_DATA_DIR` if desired. Because the profile is new,
the first run starts signed out:

- Sportsnet can sign in automatically using `ROGERS_USERNAME` / `ROGERS_PASSWORD`.
- Rogers may require a one-time manual sign-in in the Edge app window. After
  that, cookies should persist in the dedicated profile.

Other Edge options:

- `HTPC_EDGE_APP_MODE=url` (default) launches `--app=<url>` so it does not depend
  on PWAs being installed in the new profile.
- Set `HTPC_EDGE_APP_MODE=id` to use `--app-id=<id>` after installing the PWAs
  into the dedicated profile.
- `HTPC_CDP_PORT` defaults to `9222`.
- `HTPC_EDGE_EXE` can override the Edge executable path.

Stage 3 logs include `edge.launch`, `edge.cdp_ready`, `playwright.connect.attempt`,
`page.select`, `page.load_state`, `page.bring_to_front`, and `page.foreground_mismatch`.

### Diagnostic volume controls

By default the app now captures screenshots only on failures and logs at INFO level.

Environment variables:
- `HTPC_CAPTURE_SCREENSHOTS=failures` (default): save screenshot/JSON only on failure
- `HTPC_CAPTURE_SCREENSHOTS=all`: save on every activation/page-select as well
- `HTPC_CAPTURE_SCREENSHOTS=off`: disable automatic screenshots
- `HTPC_LOG_LEVEL=INFO` (default): use `DEBUG` for verbose step-by-step diagnostics, `WARNING` for quieter logs
- `GET /debug/screenshot` still captures on demand regardless of screenshot mode

Screenshots on failure are saved to `logs\screenshots\`. Rotating logs are in `logs\htpc.log` (5 MB x 3 files).

### Stage 0 logging (if needed)

```bat
curl http://127.0.0.1:8000/debug/state
```

Logs: `logs\htpc.log`; Playwright failure artifacts: `logs\failures\`.

### Screenshot verification (Stage 1 implementation)

The production app now captures a desktop screenshot after every launch/focus attempt and on window-not-found failures:

```text
logs\screenshots\<timestamp>-<stage>-<label>-<id>.png
logs\screenshots\<timestamp>-<stage>-<label>-<id>.json
```

Each JSON includes the target window info, activation attempts/result, and the foreground window at capture time. Log lines start with `screenshot.captured stage=... label=...`.

Useful labels:
- `after_activate_success` — window reported foreground
- `after_activate_failed` — foreground verification failed after retries
- `window_not_found` — expected app window never appeared
- `after_taskbar_fallback` — legacy fallback path (disabled by default)

Capture the current desktop on demand:

```bat
curl "http://127.0.0.1:8000/debug/screenshot?label=manual"
```

Returns the foreground window info plus saved screenshot/JSON paths. Inspect both the `.png` and the adjacent `.json` when checking whether the app is actually visible/fullscreen.

---

## What to Bring Back

Run the guided runner once per app and share the generated `logs\spikes\stage1-*.md` summaries (or fill in `docs/spikes/stage-1-results.md`). The key questions are:
1. Which window identifier (exe/title/class) finds each app reliably?
2. Does activation work for foreground/minimized/behind, and which fallback method is needed?
3. Does activation change a fullscreen app's rect or drop fullscreen?
4. Any Edge window title that doesn't match `sportsnet`/`rogers` presets?
5. Any lingering processes/leftover windows noticed while switching.
