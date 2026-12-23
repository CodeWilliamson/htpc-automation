# Stage 0 & Stage 1 Spike Results

Fill this in on the HTPC after running the probes in `docs/spikes/README.md`.

## Environment

| Item | Value |
|---|---|
| Windows version | |
| Display resolution / scaling | |
| Tablet mode | |
| Taskbar auto-hide | |
| Monitors | |
| Edge version | |
| Kodi version | |
| Python / venv | |

---

## Stage 0 — Baseline Failure Census

Run each endpoint 10 times from `/close-all` (or record exact starting state per run).

| Endpoint | Trials | Success | Failure stages / notes |
|---|---:|---:|---|
| `POST /netflix` | 10 | | |
| `POST /kodi` | 10 | | |
| `POST /sportsnet` | 10 | | |
| `POST /sportsnet/{team}` | 10 | | |
| `POST /rogers` | 10 | | |
| `POST /close-all` | 10 | | |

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
