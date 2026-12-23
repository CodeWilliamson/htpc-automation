# Stage 0 & Stage 1 Spike Results

Fill this in on the HTPC after running the probes in `docs/spikes/README.md`.

## Initial findings from 2026-12-23 run

- `spike_window_inventory.py` and `spike_dpi.py` worked.
- Display is 1920x1080 at 150% scaling (`GetDpiForSystem` = 144).
- **DPI mismatch confirmed:** in default/`unaware` mode, `pyautogui.size()` = `1280x720` while screenshots are `1920x1080`; in `aware` mode both are `1920x1080`. This likely breaks taskbar icon coordinate calculations unless production sets `SetProcessDpiAwareness(2)` before using pyautogui.
- **Netflix is an Edge app on this machine:** launching the Netflix app ID produced a window with `exe=msedge.exe`, `title='Netflix'`, `class='Chrome_WidgetWin_1'`. No `Netflix.exe` process was observed. (ApplicationFrameHost in the inventory belonged to the News app.)
- First activation spike run was invalid because `--title kodi` matched the Command Prompt window (its title contained `--title kodi`); Kodi was not running. Spikes now exclude helper/console windows and accept `--app kodi|netflix|sportsnet|rogers|edge`.
- `explorer.exe` launch return code was 1, but the Netflix window did open; window detection is authoritative.

## Findings from logs copied after the guided-runner run

### Valid activation spike results

| App | Scenario | Passed | Method used | rect changed |
|---|---|---:|---|---:|
| Kodi (`kodi.exe`, title `Kodi`, class `Kodi`) | foreground | 5/5 | already_foreground | 0 |
| Kodi | minimized | 5/5 | already_foreground (after SW_RESTORE) | 0 |
| Kodi | behind | 5/5 | setforeground | 0 |
| Netflix (`msedge.exe`, title `Netflix`, class `Chrome_WidgetWin_1`) | foreground | 5/5 | already_foreground | 0 |
| Netflix | minimized | 5/5 | already_foreground (after SW_RESTORE) | 0 |
| Netflix | behind | 5/5 | setforeground | 0 |

- `SetForegroundWindow` worked directly for both Kodi and Netflix from behind.
- `SW_RESTORE` + foreground recognition worked for minimized windows without rect changes.
- App window rects:
  - Kodi: `[0, 0, 1920, 1080]`
  - Netflix Edge window: `[-11, -11, 1931, 1091]`

### Production failures observed in `logs/htpc.log`

1. **PyScreeze raises `ImageNotFoundException` on the first failed taskbar match**, and `_click_taskbar_icon` re-raises it; it never retries until timeout.
   - Calls from a terminal failed after ~1s with `highest confidence = 0.210/0.437/0.591/0.336`.
   - A call from the phone happened to see the icon on the first check and succeeded.
2. **`_launch_kodi` window title matching is too loose.** Searching for `"kodi"` matched:
   - the Command Prompt running `curl ... /kodi` (`hwnd=0x8406d8`, `cmd.exe`)
   - a Chrome window whose title contained the repo description mentioning Kodi (`hwnd=0x1006ae`, `chrome.exe`)
   - Actual Kodi window was `title='Kodi'`, `exe=kodi.exe`, `class='Kodi'`.
3. **Edge CDP is not listening at all.** Sportsnet and Rogers launch and come foreground, but Playwright immediately fails:
   - `ECONNREFUSED ::1:9222` / `127.0.0.1:9222`
   - This matches the Edge default-profile / no `--user-data-dir` issue in Stage 3.
4. **Observed Edge window identifiers:**
   - Sportsnet: `title='Sportsnet'`, `exe=msedge.exe`, `class='Chrome_WidgetWin_1'`
   - Rogers: `title='Rogers Xfinity Stream'`, `exe=msedge.exe`, `class='Chrome_WidgetWin_1'`
5. **`explorer.exe` return code 1 is not a failure** for Netflix launching; the window opened and came foreground.

## Environment

| Item | Value |
|---|---|
| Windows version | windows 11|
| Display resolution / scaling | 1080p?|
| Tablet mode | yes|
| Taskbar auto-hide | no, only hides when app in focus|
| Monitors | 1|
| Edge version | |
| Kodi version | |
| Python / venv | |

---

## Stage 0 — Baseline Failure Census

Run each endpoint 10 times from `/close-all` (or record exact starting state per run).

| Endpoint | Trials | Success | Failure stages / notes |
|---|---:|---:|---|
| `POST /netflix` | 10 | |worked |
| `POST /kodi` | 10 | | sometimes did not focus|
| `POST /sportsnet` | 10 | | worked|
| `POST /sportsnet/{team}` | 10 | | worked|
| `POST /rogers` | 10 | | worked|
| `POST /close-all` | 10 | | worked|

### Baseline observations

- Log file created: yes/no
- Failure artifacts created on error: yes/no
- `/debug/state` response useful: yes/no
- Kodi window detection behavior after `EnumWindows` fix:
- Most common failure stage overall:
- Any notable log lines / artifact paths:

---

## S1.1 — Window Inventory Per App

### Netflix

- Top-level title(s):
- Class(es):
- Exe(s) / PID(s):
- Child windows/tree:
- Reliable identifier for find:
- Notes:

### Kodi

- Top-level title(s):
- Class(es):
- Exe(s) / PID(s):
- Reliable identifier for find:
- Notes (fullscreen/maximized start state, rect):

### Sportsnet / Edge app

- Top-level title(s):
- Class(es):
- Exe(s) / PID(s):
- Reliable identifier for find:
- Notes:

### Rogers / Edge app

- Top-level title(s):
- Class(es):
- Exe(s) / PID(s):
- Reliable identifier for find:
- Notes:

---

## S1.2 + S1.5 — Activation Helper Results

Fill in for each app tested. Method = `auto` first; note which fallback method was used.

### Kodi

| Scenario | Trials | Passed | Methods used | `rect_changed` count | Notes |
|---|---:|---:|---|---:|---|
| foreground | | | | | |
| minimized | | | | | |
| behind | | | | | |

- Did `SetForegroundWindow` alone work from behind? 
- Which fallback was needed, if any?
- Did activation preserve fullscreen/rect?
- Method comparison notes (`setforeground`, `alt`, `attach`, `switch`):

### Sportsnet / Edge

| Scenario | Trials | Passed | Methods used | `rect_changed` count | Notes |
|---|---:|---:|---|---:|---|
| foreground | | | | | |
| minimized | | | | | |
| behind | | | | | |

- Focus/activation notes:

### Rogers / Edge

| Scenario | Trials | Passed | Methods used | `rect_changed` count | Notes |
|---|---:|---:|---|---:|---|
| foreground | | | | | |
| minimized | | | | | |
| behind | | | | | |

- Focus/activation notes:

### Netflix

| Scenario | Trials | Passed | Methods used | `rect_changed` count | Notes |
|---|---:|---:|---|---:|---|
| foreground | | | | | |
| minimized | | | | | |
| behind | | | | | |

- Focus/activation notes:

---

## S1.3 — DPI / Scaling Findings

| Mode | Awareness label | PyAutoGUI size | Screenshot size | Win32 primary | Win32 virtual | DPI system | Window DPI |
|---|---|---|---|---|---|---|---|
| current | | | | | | | |
| aware | | | | | | | |
| unaware | | | | | | | |

- Are PyAutoGUI/screenshot coordinates consistent with Win32 rects?
- Is DPI awareness required before GUI calls?
- Taskbar height/orientation observations:
- Image matching viability conclusion:

---

## S1.4 — Netflix UWP Findings

- Top-level window identifier:
- Child window classes/roles:
- Process(es) observed:
- Does `taskkill /IM Netflix.exe` exist/apply?
- `WM_CLOSE` result:
- Recommended way to activate / maximize / close Netflix:
- Notes:

---

## Decisions / Follow-ups

- [ ] Chosen deterministic window identifiers per app:
- [ ] Activation fallback order to implement:
- [ ] DPI awareness setting to add:
- [ ] Netflix close strategy:
- [ ] Any extra Stage 2 findings (lingering processes/Windows behavior):
- [ ] Open questions for Stage 3/4:
