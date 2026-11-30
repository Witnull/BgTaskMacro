<div align="center">

# Background Task Automator

**Window-bound macro recorder and rule-based auto-clicker for Windows, powered by a local vision LLM.**

Records what you do, learns *which buttons mattered*, and keeps clicking them in the background, without taking over your mouse.

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![UI](https://img.shields.io/badge/UI-PyQt6-41CD52)
![Vision](https://img.shields.io/badge/vision-Gemma%204%20via%20llama.cpp-orange)
![Runs](https://img.shields.io/badge/inference-100%25%20local-success)

<img src="assets/UI.png" alt="Background Task Automator main window with the floating HUD" width="860"/>

</div>

---

## Why this exists

Classic macro tools (TinyTask, AutoHotkey recordings) replay *coordinates*. That breaks the moment a button moves, a popup appears, or a screen is not ready yet, and it hijacks your cursor while it runs.

This project takes a different approach:

| Problem with classic macros | How this tool handles it |
|---|---|
| Hijacks the real mouse and keyboard | Sends Win32 messages straight to the target window, so **your cursor stays free** |
| Replays blindly at fixed coordinates | Clicks **only when the recorded button is actually visible** in its region |
| Breaks when the background changes (games, video) | Matches on button core and edge gradients, not the surrounding pixels |
| Fires on dimmed or covered buttons (modals, overlays) | **Overlay/dim rejection** plus an LLM "is this active?" check |
| Cannot tell a button from a blank click | Local vision LLM classifies each recorded click as *button / icon / blank* |
| One-shot playback | **Watch mode**: learned rules run indefinitely until you stop them |

Everything runs **locally**. No cloud API, no telemetry, no account.

---

## Features

- **Background execution.** Win32 `PostMessageW` input targeted at a specific window handle (HWND), with automatic child-control resolution.
- **TinyTask-style recording.** `F9` records clicks and keys inside the chosen window. Each left click also stores a small button crop plus a watch region.
- **Learns rules from your recording.** Gemma 4 labels each button (for example *Skip*, *Confirm*, *Tap to close*), detects whether it has text or is icon-only, and turns blank-area clicks into sequential follow-up steps.
- **Watch mode (indefinite).** Each rule says "when *button X* appears in its region, click it, then replay what you did next", with a cooldown derived from your original timing.
- **Robust visual matching.** A multi-stage OpenCV pipeline with LLM verification (see [How matching works](#how-matching-works)).
- **Handles hard UI cases.** Borderless text buttons, icon-only buttons, changing game backgrounds, and dimmed buttons behind overlays.
- **Local Gemma 4 vision server.** Auto-launches `llama-server` with the vision projector and speculative-decoding draft model, and reuses a server that is already running.
- **Run history with simple CRUD.** Every run is auto-saved. Load, rename, delete, or promote a run to an official macro.
- **Floating HUD.** A compact always-on-top status overlay with Play/Stop and Record controls.
- **Editable action table.** Inline editing, duplicate, copy/paste (JSON-compatible), reorder, and delete.

---

## Screenshot walkthrough

The screenshot above shows the main window while a learned macro runs in watch mode:

1. **Target Window.** Pick any open window by title. It is bound by HWND, so it can stay in the background.
2. **Macro Controls.** Record, Stop, repeat count, speed, *Record clicks as Smart Click*, *Watch mode*, *Show HUD*, the **Runs…** history dialog, and Load/Save JSON.
3. **Vision Locator.** Endpoint and model name of the local llama.cpp server (defaults to Gemma 4).
4. **Add Action.** Manual action builder with point picking (`F6`).
5. **Action Sequence.** Learned **Smart Click** rows show the label the LLM assigned and the size of the watch region.
6. **HUD (right).** Live state, for example `Rule 13 fired | total 17`.

---

## Architecture

```mermaid
flowchart LR
    subgraph UI["PyQt6 UI"]
        A[Main window / action table]
        H[Floating HUD]
        R[Runs dialog - CRUD]
    end

    subgraph Core["Automation core"]
        REC[Recorder - GetAsyncKeyState polling]
        RULES[Rule builder]
        WATCH[Watch loop]
        BE[Win32 backend - PostMessage / PrintWindow]
    end

    subgraph Vision["Vision pipeline"]
        TM[OpenCV template matching]
        DIM[Dim / overlay rejection]
        LLM[Gemma 4 via llama-server]
    end

    A --> REC --> RULES --> WATCH
    WATCH --> BE
    BE -->|window capture| TM --> DIM --> LLM
    LLM -->|verified hit| BE
    RULES -->|classify + label| LLM
    A --> R
```

**Runtime flow**

1. **Record.** Clicks and keys are captured with their timing. Each left click stores a button crop and a watch region.
2. **Learn.** After you stop, Gemma classifies each crop (button / icon / blank), labels it, and sets `verify_text`.
3. **Build rules.** Each Smart Click becomes a *trigger*. The actions that follow it (until the next trigger) become its *follow-ups*.
4. **Watch.** One background capture per cycle is shared by all rules. A rule fires only when its button is found, verified, and off cooldown.

---

## How matching works

Template matching alone either misses things or misfires, so detection is layered and strict.

```
Window capture (PrintWindow, mss fallback)
        |
        v
Crop to the recorded region only  (~340x220 px, not the whole window)
        |
        v
1. Full grayscale match          --> accept on a strong score
2. Inner-core gray + Sobel edge  --> both must agree at the same location
3. Icon-only: color + edge       --> for textless, full-icon buttons
4. Borderless text: edge stroke  --> must be verified by the LLM
        |
        v
Dim / overlay guard    reject if contrast or brightness collapsed
        |
        v
LLM verification (text buttons)  "Is this active, and does it say <label>?"
        |
        v
Click the matched center
```

Design choices:

- **Region-only matching.** The detector never looks at the full window, which makes it fast and less prone to false positives.
- **Core-based matching.** The inner ~65% of the button is matched, so changing scenery around the edges does not break detection.
- **Dim guard.** Normalized correlation ignores brightness. A button dimmed by a modal still correlates highly, so contrast and mean intensity are checked explicitly.
- **Text vs icon.** Text buttons get LLM label verification. Icon-only buttons rely on color and edge agreement.
- **LLM as verifier.** A ~4B vision model is unreliable at pixel-accurate grounding but good at reading labels. It is used to classify, label, and verify, not to localize.

---

## Local vision model

The app starts and manages `llama-server` itself:

| Component | File (in `model/`) |
|---|---|
| Main model | `gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf` |
| Vision projector | `gemma-4-E4B-it-QAT-mmproj-BF16.gguf` |
| Speculative draft (MTP) | `mtp-gemma-4-E4B-it-Q8_0.gguf` |

Launch settings: full GPU offload, flash attention, `q8_0` KV cache, single slot, reasoning off, prompt-cache reuse, and bounded image-token budgets. If a server already answers on `127.0.0.1:8080`, it is reused.

Typical inference cost with Gemma 4 E4B QAT on a consumer NVIDIA GPU: roughly **0.5 to 1.3 s** for a full-window query. Region-only template matching takes **milliseconds**, and the LLM is only consulted for labeling and verification.

---

## Getting started

### Requirements

- Windows 10 / 11
- Python 3.10+
- An NVIDIA GPU is recommended (a CUDA build of llama.cpp is expected in `exe/`). CPU also works but is slower.

### Install

```bat
setup.bat
```

This creates `venv\`, installs `requirements.txt`, and checks for `llama-server.exe` and the GGUF models.

### Add the model files

```
model/   Gemma 4 GGUF + mmproj (+ optional MTP draft)
exe/     llama.cpp release containing llama-server.exe (e.g. llama-windows-x64-cuda12.4)
```

### Run

```bat
run.bat                 :: with a console
run_background.vbs      :: no console window
```

---

## Usage

### Record and run an auto-clicker in about a minute

1. Select the target window and press **Refresh** if needed.
2. Make sure **Record clicks as Smart Click** and **Watch mode** are checked.
3. Press **F9**, then click the buttons you want to automate inside the target window. Press **F9** again to stop.
4. Wait a moment while Gemma labels each button (the status bar shows *Learned N rule(s)*).
5. Press **F8**. The tool now watches the window and clicks those buttons whenever they appear, until you press **F8** again.

### Hotkeys

| Key | Action |
|---|---|
| `F6` | Pick a point (capture client coordinates) |
| `F8` | Play / Stop (watch mode or sequential playback) |
| `F9` | Record / Stop recording |

### Action types

| Type | Behavior |
|---|---|
| Left / Right / Middle / Double Click | Fixed-coordinate click via `PostMessage` |
| Key Press | Virtual-key press (with `WM_CHAR` for printable keys) |
| **Smart Click** | Click only when the recorded button is found in its region |
| LLM Click | Describe a button in words, and Gemma locates it in the full window |

### Run history (CRUD)

Press **Runs…** to open the history dialog.

| Folder | Purpose |
|---|---|
| `autosaves/` | Every run is auto-saved when recording ends and when playback starts (deduplicated, newest 100 kept) |
| `saved_macros/` | Macros you saved officially |

In the dialog you can **Load**, **Save as Official**, **Rename**, **Delete**, or **Delete All Auto**.

---

## Project layout

```
BgTaskAutomator/
├── assets/                 README images
│   └── UI.png
├── autosaves/              auto-saved runs (git-ignored)
├── saved_macros/           official saved macros
├── exe/                    llama.cpp binaries (git-ignored)
├── model/                  Gemma 4 GGUF files (git-ignored)
├── bg_task_automator.py    application (UI, recorder, vision, rules)
├── requirements.txt
├── setup.bat               venv + dependency + model check
├── run.bat
├── run_background.vbs
└── README.md
```

### Main components in `bg_task_automator.py`

| Component | Responsibility |
|---|---|
| `Win32Backend` | Window enumeration, `PrintWindow` capture (with `mss` fallback), `PostMessage` clicks and keys |
| `GemmaServer` | Finds the model, mmproj and draft files, then launches and stops `llama-server` |
| `match_template` | Multi-stage OpenCV matching with the dim/overlay guard |
| `classify_button_with_llm`, `verify_button_with_llm` | Gemma 4 classification, labeling and verification |
| `build_rules` and the watch loop | Turn a recording into trigger/follow-up rules and run them indefinitely |
| `RunStore`, `RunsDialog` | Autosave and CRUD for runs and macros |
| `MiniHUD` | Floating status overlay |

---

## Limitations

- **Windows only.** It relies on Win32 and GDI APIs.
- **Message-based input is not universal.** Some games and apps ignore `PostMessage` input (for example those using raw input or anti-cheat). Standard windows, many emulators, and most desktop apps work.
- **Capture depends on the app.** `PrintWindow` can return black frames for some GPU-rendered windows. The tool falls back to screen-region capture, which needs the window to be visible and not covered.
- **Matching is scale-sensitive.** If the target window is resized or the UI scale changes after recording, re-record the affected steps.
- **Small local model.** Gemma 4 E4B is used for classification, labeling and verification. Pixel-accurate localization is done by the OpenCV stage.
- **Use responsibly.** Automating third-party software may violate its terms of service. This project is for personal and educational use.

---

## Tech stack

Python · PyQt6 · OpenCV · NumPy · Pillow · mss · httpx · Win32 API (`ctypes`) · llama.cpp · Gemma 4

---

## Roadmap

- [ ] Multi-scale template matching for resized windows
- [ ] Per-rule enable/disable and priority in the UI
- [ ] Conditions (for example "only if X is *not* visible") and rule chaining
- [ ] Optional OCR for text-button verification without the LLM
- [ ] Packaged `.exe` build

---

## Acknowledgements

- Inspired by [MerlinClicker](https://github.com/chienthan2vn/MerlinClicker) and TinyTask.
- [llama.cpp](https://github.com/ggml-org/llama.cpp) for local inference, and Google's Gemma models.

---

<div align="center">
<sub>A personal project, built for learning and experimentation.</sub>
</div>
