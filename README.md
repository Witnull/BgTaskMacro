<div align="center">

# Background Task Automator

**Lightweight, window-bound macro recorder and visual Smart Auto-Clicker for Windows — powered by pure OpenCV (no LLM required).**

Records what you do, detects buttons visually in milliseconds, and keeps clicking in the background without taking over your mouse.

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![UI](https://img.shields.io/badge/UI-PyQt6-41CD52)
![Vision](https://img.shields.io/badge/vision-OpenCV-5C3EE8)

<img src="assets/UI.png" alt="Background Task Automator main window" width="860"/>

</div>

---

## Why this exists

Classic macro tools (TinyTask, AutoHotkey recordings) replay blind coordinates and hijack your mouse cursor.

This tool takes a different approach:

| Problem with classic macros | How this tool handles it |
|---|---|
| Hijacks the real mouse and keyboard | Sends Win32 `PostMessageW` straight to the target window, so **your cursor stays free** |
| Replays blindly at fixed coordinates | **Smart Click** only fires when the recorded button is actually visible in its region |
| Breaks when the background changes (games, video) | Matches on button core, RGB color, and Sobel edge strokes — not surrounding pixels |
| Fires on dimmed or covered buttons (modals, overlays) | Built-in **dim / overlay rejection** checks local brightness and contrast |
| Heavy GPU/LLM overhead | **Pure OpenCV** — instant startup, millisecond matching, zero LLM or API required |
| Rigid one-shot playback | **Smart + Normal chaining**: repeat normal clicks infinitely after a Smart Click until the next Smart Click appears |

Everything runs **100% locally** with zero cloud APIs and zero external model servers.

---

## Features

- **Background execution.** Win32 `PostMessageW` input targeted at a specific window handle (HWND), with optional child-control resolution.
- **TinyTask-style recording (`F9`).** Captures clicks and keys inside the chosen window with original timing. Left clicks store a small button crop and watch region; flat/blank areas automatically convert to normal `Left Click`s.
- **No-LLM Smart Clicks (multi-scale).** Pure OpenCV visual matching (grayscale, inner-core + Sobel edge, RGB + edge, stroke matching) with dim/overlay rejection and automatic scaling for resized windows.
- **Smart + Normal click chaining (`Smart → Normal (loop) → Smart → repeat`).** Combine Smart Clicks and normal clicks freely: when a Smart Click fires, any normal clicks/keys placed after it loop continuously until another Smart Click appears, which resets the loop and clicks the new trigger.
- **Per-rule enable/disable, priority & conditions.** Toggle any row on/off via its checkbox, drag-and-drop rows to set priority, and right-click any Smart Click to attach `unless` (only if NOT visible) or `if` (only if IS visible) guard conditions.
- **Parallel windows run.** Click `+` in the top tab bar to bind and run multiple windows simultaneously in the background, with a `Stop All` control when 2+ sessions are active.
- **Simplified UI & compact Settings.** Clean main window with a small `Settings` dialog for Repeat count, Speed, Smart match threshold, Normal-loop toggle, child-control resolution, and HUD visibility.
- **Floating HUD.** Compact always-on-top status overlay with Play/Stop (`F8`) and Record (`F9`) controls.
- **Smart run history (`Runs…`).** Keeps the newest **3** auto-saved runs in `autosaves/` (and skips auto-saving when a loaded macro is run without changes), plus unlimited official macros in `saved_macros/`.

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["PyQt6 UI"]
        A[Main window & drag-drop table]
        S[Compact Settings dialog]
        H[Floating HUD]
        R[Runs dialog - CRUD]
    end

    subgraph Core["Automation core"]
        REC[Recorder - GetAsyncKeyState polling]
        RULES[Rule builder - Smart + Normal groups]
        WATCH[Smart Watch / Playback loop]
        BE[Win32 backend - PostMessage / PrintWindow]
    end

    subgraph Vision["Pure OpenCV pipeline"]
        TM[Multi-stage template + Sobel + RGB matching]
        DIM[Dim / overlay rejection]
    end

    A --> REC --> RULES --> WATCH
    A --> S
    A --> R
    A --> H
    WATCH --> BE
    BE -->|window capture| TM --> DIM -->|hit| BE
```

---

## How Smart matching works

Detection runs purely on CPU with OpenCV in a few milliseconds per frame:

```
Window capture (PrintWindow, mss fallback)
        |
        v
Crop to the recorded region (~340x220 px around the button)
        |
        v
1. Full grayscale match          --> accept on strong score (>= threshold)
2. Inner-core gray + Sobel edge  --> both must agree within 4 px
3. Color RGB + Sobel edge        --> handles icons & colored buttons on moving BG
4. High-confidence edge stroke   --> handles borderless text on changing BG
        |
        v
Dim / overlay guard              --> reject if local contrast or brightness collapsed
        |
        v
Click the matched center
```

---

## Smart + Normal click chaining

In **Smart Watch** mode, the order of rows in your table defines the flow (drag and drop rows to rearrange at any time):

```
1. Smart Click  'Start'      <- watches until 'Start' appears, then clicks it
2.   ↳ Left Click ↻          <- repeats infinitely while waiting for the next Smart Click
3. Smart Click  'Confirm'    <- as soon as 'Confirm' appears, resets the loop and clicks it
                                (then repeats the cycle)
```

- **All Smart Clicks (no normal clicks):** every Smart Click watches its region and fires whenever it appears (with cooldown).
- **Smart + Normal mix:** normal clicks/keys placed after a Smart Click loop until another Smart Click appears (configurable in `Settings`).
- **Normal clicks only:** runs sequentially using the `Repeat` count (`0 = infinite`) and `Speed` from `Settings`.

---

## Getting started

### Requirements

- Windows 10 / 11
- Python 3.10+

### Install

```bat
setup.bat
```

This creates `venv\` and installs `requirements.txt` (`PyQt6`, `pillow`, `mss`, `numpy`, `opencv-python`).

### Run

```bat
run.bat                 :: with a console
run_background.vbs      :: no console window
```

---

## Usage

### Quick start

1. Select the target window (press **Refresh** if needed).
2. Keep **Record Smart** and **Smart Watch** checked.
3. Press **F9**, click the buttons you want to automate in the target window, and press **F9** again to stop.
4. Drag rows to reorder or use **To Smart** / **To Normal** to build a `Smart → Normal → Smart` chain.
5. Press **F8** to start/stop background execution.

### Hotkeys

| Key | Action |
|---|---|
| `F6` | Pick a point (capture client coordinates) |
| `F8` | Play / Stop |
| `F9` | Record / Stop recording |

### Action types

| Type | Behavior |
|---|---|
| Left / Right / Middle / Double Click | Fixed-coordinate click via `PostMessageW` |
| Key Press | Virtual-key press (with `WM_CHAR` for printable keys) |
| **Smart Click** | Visual OpenCV trigger — clicks only when the button appears in its region |

### Run history (`Runs…`)

| Folder | Purpose |
|---|---|
| `autosaves/` | Auto-saved runs when recording stops or a modified macro starts (newest **3** kept; unchanged loaded runs are skipped) |
| `saved_macros/` | Official macros you explicitly saved |

---

## Project layout

```
BgTaskAutomator/
├── assets/                 README images
├── autosaves/              auto-saved runs (max 3, git-ignored)
├── saved_macros/           official saved macros
├── bg_task_automator.py    application (UI, recorder, OpenCV vision, watch engine)
├── requirements.txt
├── setup.bat               venv + dependency setup
├── run.bat
├── run_background.vbs
└── README.md
```

---

## Limitations

- **Windows only.** Relies on Win32 and GDI APIs.
- **Message-based input is not universal.** Some games/apps ignore `PostMessage` (raw input or anti-cheat). Standard desktop apps and many emulators work.
- **Capture depends on the app.** If `PrintWindow` returns a black frame for GPU-rendered windows, the tool falls back to `mss` screen capture (which requires the window to remain visible).

---

## Tech stack

Python · PyQt6 · OpenCV · NumPy · Pillow · mss · Win32 API (`ctypes`)

---

## To do

- [x] Multi-scale template matching for resized windows
- [x] Per-rule enable/disable and priority in the UI
- [x] Conditions (for example "only if X is *not* visible") and rule chaining
- [x] Parallel windows run
---

## Acknowledgements

- Inspired by [MerlinClicker](https://github.com/chienthan2vn/MerlinClicker) and TinyTask.
