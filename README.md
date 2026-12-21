<p align="center">
  <img src="assets/icons/tray_icon.png" alt="ENE icon" width="96" />
</p>

<h1 align="center">ENE</h1>

<p align="center">
  <strong>A desktop AI companion with Live2D presence, long-term memory, and screen awareness.</strong>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.ko.md">한국어</a> ·
  <a href="README.ja.md">日本語</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" />
  <img alt="PyQt6" src="https://img.shields.io/badge/PyQt6-Desktop-41CD52?logo=qt&logoColor=white" />
  <img alt="Avatar" src="https://img.shields.io/badge/Avatar-Live2D%20%26%20Image-FF6B81" />
  <img alt="UI Languages" src="https://img.shields.io/badge/UI-EN%20%7C%20KO%20%7C%20JA-6E56CF" />
  <img alt="Coverage Gate" src="https://img.shields.io/badge/coverage%20gate-80%25-1f883d" />
  <img alt="Status" src="https://img.shields.io/badge/status-active%20development-1f883d" />
</p>

<p align="center">
  <a href="#preview">Preview</a> •
  <a href="#why-ene">Why ENE</a> •
  <a href="#features-at-a-glance">Features</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#feature--setup-guides">Guides</a> •
  <a href="#documentation">Docs</a> •
  <a href="#development--local-build">Development</a>
</p>

> [!IMPORTANT]
> **Source-only distribution:** Prebuilt APKs, Windows ZIPs, Cubism Core, and Live2D model files are not included in this repository. Follow the [Core setup and local build guide](docs/en/source-only-build.md) before running or building ENE.

---

## Preview

| Desktop companion | Chat and controls |
| :---: | :---: |
| ![ENE desktop preview](docs/screenshots/ene-desktop-preview.png) | ![ENE desktop preview 2](docs/screenshots/ene-desktop-preview-2.png) |

---

## Why ENE?

ENE is not a generic chat window—it is built around **presence**. It lives on your desktop as an expressive Live2D or image companion that remembers your conversations over time, understands what is on your screen when invited, speaks with lip-synced voice output, and fits naturally into daily workflows like journaling, Obsidian notes, and mobile companion chats.

- **Expressive Desktop Presence** — Always-on Live2D overlay with pose-driven conversation motion, emotion-linked gestures, and model-aware lip-sync, plus a lightweight **Image Avatar Mode** for custom art or generated character sets.
- **Memory & Continuity** — Multi-layered long-term memory (summaries, topic clues, experience recall, user/ENE profiles), multi-axis mood state, short/long-term goals, scheduled promise follow-ups, **Life Records** between sessions, and conversation calendar statistics (**Time Together**).
- **Shared Visual Context (PC & Mobile)** — Share specific windows or multiple monitors on Windows for on-demand screen questions or periodic proactive observations, with inspectable scene summaries—and extend the same experience to the paired Android companion app (`ENE_APP`) with camera sharing.
- **Flexible Providers & Markdown Prompts** — Mix and match LLM, TTS, and embedding providers, enable automatic web search, run `/diary` and `/note` (Obsidian CLI) workflows, and customize ENE's personality through plain Markdown files without touching Python code.

> [!NOTE]
> ENE is an actively developed personal open-source project. It is used daily in a local Windows workflow, while onboarding, packaged releases, and cross-environment testing continue to evolve.

---

## Features at a Glance

| Area | Highlights |
| :--- | :--- |
| **Avatar & Presence** | Tray-based PyQt6 desktop overlay, Live2D pose-driven conversation motion & emotion gestures, model-aware viseme lip-sync, Image Avatar mode with per-emotion placement |
| **Memory & State** | Long-term memory summaries & facts, topic memory (`knowledge_map.json`), past experience recall, user & ENE profiles, multi-axis mood engine, short/long-term goals (`ene_goals.json`), promise follow-ups, Life Records, **Memory Manager → Time Together** stats |
| **Screen & Camera Awareness** | Windows multi-monitor or single-window sharing, screen questions (text & voice), proactive observation with configurable intervals, inspectable **Seen Scene** summaries, lock/UAC/sleep protection, paired Android camera sharing |
| **Voice (TTS & STT)** | `GPT-SoVITS HTTP` (with streaming), `Genie-TTS HTTP`, `Fish Audio`, `OpenAI Audio Speech` / OpenAI-compatible, `ElevenLabs`, browser TTS, push-to-talk (PTT) with TTS interruption |
| **Daily Workflows** | Image & document attachments, automatic local web search, `/diary` journaling, `/note` plan-and-execute workflows, Obsidian CLI integration with checked-file context, calendar event extraction, quiet away greetings (no screen capture) |
| **Providers & Companion** | LLM support for `Google Gemini`, `OpenAI`, `Anthropic Claude`, `OpenRouter`, `DeepSeek`, `Ollama`, and `Custom API`; UI locales in **English**, **Korean**, and **Japanese**; paired mobile companion (`ENE_APP`) sync |

---

## Quick Start

### Prerequisites

- **Python 3.11+** (Windows recommended for full desktop overlay and screen-sharing features)
- **Cubism Core for Web** (required for Live2D mode) — install manually via [docs/en/source-only-build.md](docs/en/source-only-build.md)
- **Your own Live2D model** (`.model3.json`) or an **emotion image folder** for Image Avatar mode

### 1. Create a virtual environment and install dependencies

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

### 2. Run ENE

```powershell
python main.py
```

ENE launches as a PyQt6 desktop app with a system tray icon. Right-click the tray icon to open **Settings**.

### 3. Recommended First-Time Setup

1. Launch ENE with `python main.py` and open **Settings** from the tray icon.
2. Select your LLM provider, model, and API key.
   - Save your changes to continue the conversation with the new settings starting with your next message. The previous model finishes any reply in progress. To keep sharing your screen or mobile camera after switching models or providers, turn sharing back on.
   - For Gemini, choose a [supported level](https://aistudio.google.com/docs/thinking#thinking-levels) under **LLM Settings → Model and response style → Thinking Level**. Try **Minimal** for faster replies with `gemini-helium`. Choose **Model default** to clear the override.
   - ENE saves the thinking level per model. The menu stays hidden when ENE cannot verify which levels a model supports.
3. Choose your own Live2D `.model3.json` file (and verify its expression names), or switch to **Image Avatar Mode**.
4. Fill in the **User Profile** and **ENE Profile** fields so responses feel grounded from the start.
5. Configure **Google Gemini (`gemini-embedding-2`)** for memory embeddings.
6. Confirm text chat works cleanly first, then enable and tune TTS.
7. Enable **Obsidian CLI** integration only if you want ENE to read and update local notes.

### Recommended Baseline Stack

If you want a practical starting point that balances chat quality, stable memory retrieval, and expressive character voice:

| Role | Recommended Provider | Notes |
| :--- | :--- | :--- |
| **Main LLM** | `Google Gemini` | Start with the default Gemini model after entering your API key |
| **TTS** | `GPT-SoVITS HTTP` | Best for character-like speech; start your GPT-SoVITS server before testing |
| **Embeddings** | `Google Gemini` (`gemini-embedding-2`) | Recommended embedding model for ENE's memory retrieval workflow |

> [!TIP]
> UI locales are included for **English**, **Korean**, and **Japanese**. Prompt language, response language, and spoken TTS language depend on your chosen provider, prompt files, and model configuration.

---

## Feature & Setup Guides

Click any section below to expand detailed setup steps, controls, and troubleshooting.

<details>
<summary><strong>GPT-SoVITS Quick Setup, Streaming & Troubleshooting</strong></summary>

GPT-SoVITS is usually the easiest way to give ENE a personal, character-like voice rather than a generic assistant tone.

**Setup Steps**
1. Start your GPT-SoVITS HTTP server first.
2. Open **Settings** from the ENE tray icon and go to the TTS section.
3. Set the provider to `GPT-SoVITS HTTP`.
4. Enter your server address in `API URL`.
5. Set a valid reference audio file path in `Reference Audio Path` and its exact transcript in `Reference Text`.
6. Confirm the reference language and target language, then save.
7. Verify normal text chat and non-streaming speech playback before enabling extra options.

> For best results, use a short, clean reference audio clip whose transcript and language settings match the spoken sample exactly. If you want to match ENE's default companion feel quickly, Japanese is the easiest language to start with.

**Enabling Streaming Mode**
- Enable `Use GPT-SoVITS streaming TTS` under `Voice settings → Voice output (TTS)` to start speaking earlier during replies.
- Always confirm standard non-streaming playback is stable before turning on streaming.

**Common Issues**
- **No speech at all**: Verify the GPT-SoVITS server is running, `API URL` is accurate, and the active TTS provider is set to `GPT-SoVITS HTTP`.
- **Text chat works but ENE does not speak**: Check that TTS itself is enabled, not just the provider fields.
- **Unstable or unnatural voice**: Reference audio, reference text, and language values do not match closely enough.
- **Streaming cuts out or lags**: Disable streaming first to verify standard playback, then re-enable and compare.
- **Weak voice quality**: Try a cleaner reference sample with an exact transcript and matching language settings.
- **Voice works but does not sound like ENE**: Adjust the spoken style in `sub_prompt_body.md` and review TTS settings together.

</details>

<details>
<summary><strong>Screen Sharing, Proactive Observation & Mobile Camera Sharing</strong></summary>

**Windows Screen Sharing**
- Open **⋯ → Screen Share** (top-right) to toggle **View screen when asking** and **Proactively speak on screen changes** independently.
- Choose one or more monitors under the **Full Screen** tab (multiple selected monitors are stitched according to their desktop layout) or choose a single app window under the **Window** tab.
- Voice questions capture the frame at the moment recording ends.
- Any API-compatible vision/screen endpoint can attempt screen questions even if the model is new or its metadata cannot be queried.

**Privacy, Lock Handling & Controls**
- Capture and transmission pause automatically during Windows lock, UAC prompts, and sleep. After resume, sharing continues from fresh frames if the selected target is still valid; if a window closed, monitor layout changed, or the Windows session logged off/disconnected, select the target again.
- While sharing is active, a small monitor icon appears in the top-left corner. Click it to inspect the shared target, active modes, receiving model, and whether it is local or remote. Click **Stop Sharing** to end both modes together.

**Proactive Observation & Scene Summaries**
- By default, proactive observation checks for visual changes every **30 seconds** and requests a model judgment at most once every **300 seconds (5 minutes)** when changes are detected. Adjust both values in PC **Settings → Behavior → Detection & logs → Speak proactively by watching screen** or mobile **⋯ → Screen observation settings** (changes sync to both).
- Replies that include a scene summary display a **photo frame icon**. Click it to open the **Seen Scene** dialog and read the summary. Configure how many subsequent turns reference that summary in the same settings (default: **5 turns**; setting **0** still lets you open the summary on that reply).

**Editing or rerolling a screen or camera question**
- On the device that sent the last question, keep the same sharing session active. Saving an edit or rerolling a reply prompts you to choose **Yes** to resend the previous image or **No** to capture a new image from the same source. Close the dialog to cancel.
- The new reply updates the scene summary. ENE keeps the last capture in PC memory until the next question, the end of sharing, or a conversation reset. Manually attached photos are reused as attachments.

**Paired Android App (`ENE_APP`) Camera Sharing**
- In the paired Android app, open **＋ → Camera Share** to select the front/rear lens and the same two modes.
- PC questions use the selected PC screen, while mobile questions use the phone camera. Proactive observation follows whichever device asked most recently and stops if disabled on that device.

</details>

<details>
<summary><strong>Live2D Conversation Motion (Pose-Driven Mode & Gestures)</strong></summary>

Choose **Pose-driven** under PC **Settings → Model Settings → Response Motion → Movement Mode** (default is **Classic ENE**; previous gaze-first selections migrate to Pose-driven).

- **Motion Presets**: Choose from `Default`, `Restrained`, `Lively`, or `Gentle`. In `Restrained`, nods become brief acknowledgments; in `Gentle`, head shakes become softer refusal motions.
- **Emotion Motions on Expressions**: Enable **Add emotion motion to expressions** so head and body move with the active expression. Select a file under **Model Expressions** to inspect its **Linked emotion motion** (for example, `happy` defaults to **Auto (Joy)**). Assign a specific motion or **Expression only** and save; choosing **Auto** restores filename-based mapping. Mappings are saved per model.
- **Adding Custom Expressions**: Drop `*.exp3.json` files into the `emotions` folder next to your model and click **Refresh** next to **Model Expressions**. Expressions without an automatic match show only the facial expression until you assign a motion.
- **Intensity & Multi-Beat Gestures**: Adjust head and body intensity for both emotion motions and response gestures independently from **0% to 200%** (Pose-driven keeps body Z neutral). When **Use response gestures** is enabled, set **Max extra repeats for this model** from **0 to 3** (default `0` plays once; longer spoken replies replay up to the configured count at `100%`, `90%`, and `80%` intensity).
- **Mobile Sync**: Updating PC ENE and `ENE_APP` together keeps the phone character synced with the current model's expression links, preset, intensity, and repeat count. Returning to the mobile screen restores the current expression and resumes emotion motions on the next reply.

</details>

<details>
<summary><strong>Image Avatar Mode</strong></summary>

Use **Image Avatar Mode** when you prefer static character art or generated images over a full Live2D rig.

- Put emotion-named image files in a single folder and switch the avatar mode to `image` in **Settings**.
- A `normal` image is required. Name files using English emotion keys such as `normal.png`, `happy.png`, `sad.png`, or `angry.webp` (supported extensions: `.png`, `.webp`, `.jpg`, `.jpeg`).
- Registered emotion filenames are automatically fed into the internal prompt so the model selects only emotions present in your folder.
- In **Settings**, preview each emotion image and independently tune `scale`, `x`, and `y` placement. During TTS playback, speaking is indicated with a gentle vertical bounce rather than mouth-swap frames.

</details>

<details>
<summary><strong>Life Records (Between-Session Activity)</strong></summary>

**Life Records** describe what ENE did in a text-based world while you were away. The feature is **disabled by default**—enable it under `Settings → Behavior → Detection & logs → Life records` (default minimum elapsed time: **60 minutes**).

- Edit ENE's freeform Markdown world under `Settings → Prompts → Life World` (`%AppData%/ENE/prompts/life_world.md`). Leaving it intentionally empty skips generation while normal chat continues.
- A session with a user-approved, saved conversation summary establishes a time anchor when that session ends (automatic summaries also require review before saving). On a later run that starts with an empty chat after the configured time elapses, the first normal message can generate a life record and inject it as temporary context for the normal reply (up to two sequential LLM calls, with combined token usage reported).
- Sending a normal message too early preserves the unused anchor but closes that run's generation window; commands and chat clears do not consume or reopen it. Rerolling a reply does not regenerate the record, and generation or storage errors never block normal chat.
- Browse saved records by date via `··· → Life records`. Past records are read-only; only the newest record can be regenerated (retaining the previous version if regeneration fails).

**Backup these 3 files together** when moving or restoring ENE data:
- `%AppData%/ENE/life_records.json`
- `%AppData%/ENE/life_session_state.json`
- `%AppData%/ENE/prompts/life_world.md`

See [docs/life_records.md](docs/life_records.md) (Korean) for full operation, recovery, and privacy details.

</details>

<details>
<summary><strong>Voice (TTS / STT), Lip-Sync & Push-to-Talk</strong></summary>

**Supported TTS Paths**
- `GPT-SoVITS HTTP` (non-streaming & streaming)
- `Genie-TTS HTTP`
- `Fish Audio` — see [docs/fish-audio-tts.md](docs/fish-audio-tts.md) (Korean)
- `OpenAI Audio Speech` & `OpenAI Compatible Audio Speech`
- `ElevenLabs`
- Browser speech synthesis

**Lip-Sync & Interruption**
- ENE synchronizes visible text, audio playback, and Live2D mouth motion. Rich Live2D models use model-aware lip-sync profiles and viseme blending; simpler models fall back to standard mouth-open movement.
- Push-to-talk (PTT) immediately interrupts active TTS playback so voice input never competes with ENE speaking.
- Default PC max recording duration is **30 seconds** and can be customized from **1 to 300 seconds** via `stt_max_record_sec` in `%AppData%/ENE/config.json`. Mobile voice input respects the same setting up to **30 seconds**.

</details>

<details>
<summary><strong>Notes, Diary & Obsidian CLI Integration</strong></summary>

ENE provides two note-oriented slash commands:
- `/diary` — local diary-style writing and completion follow-up
- `/note` — structured plan-and-execute note workflows

When **Obsidian CLI** integration is enabled, ENE can browse checked Obsidian files, include selected file context in prompts, and execute controlled note actions. See [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md) (Korean) for the supported CLI command reference.

</details>

<details>
<summary><strong>Prompt Files & User Data Directory (<code>%AppData%/ENE</code>)</strong></summary>

ENE stores user-editable configuration, state, and Markdown prompts in your local user data directory (`%AppData%/ENE` on Windows):

| Path | Purpose |
| :--- | :--- |
| `config.json` | Runtime settings, feature toggles, and model paths (preserved across restarts) |
| `api_keys.json` | Provider API keys and secrets (never commit) |
| `memory.json` | Long-term memory summaries, facts, and metadata |
| `knowledge_map.json` | Keyword-based topic memory clues |
| `user_profile.json` | Learned and user-edited profile facts |
| `ene_goals.json` | ENE short-term and long-term goal state |
| `calendar.json`, `mood_state.json`, `obs_config.json` | Calendar signals, mood axes, and Obsidian settings |
| `life_records.json`, `life_session_state.json` | Life Records data and session anchor state |
| `prompts/base_system_prompt.md` | ENE's core identity, relationship, and behavior |
| `prompts/sub_prompt_body.md` | Speaking style and extra behavioral rules |
| `prompts/emotion_guides.md` | Emotion keys and expression usage guidance |
| `prompts/life_world.md` | Freeform Markdown world used by Life Records |

Normal chat assembles the base prompt, code-generated analysis/schedule/promise rules, runtime contract, sub-prompt body, and model-aware emotion guidance. `/note` planning uses a tighter, dedicated context.

> [!WARNING]
> Keep real secrets strictly in `api_keys.json`. Never commit personal API keys, private model assets, voice samples, memory files, profiles, or debug logs to public repositories.

</details>

---

## Documentation

> [!NOTE]
> The essential setup and local build guide is available in English, Korean, and Japanese. Additional operational references below are currently maintained in Korean.

| Document | Language | Topic |
| :--- | :---: | :--- |
| [docs/en/source-only-build.md](docs/en/source-only-build.md) | EN / KO / JA | Cubism Core manual setup, hash verification, and PC / Android local builds |
| [docs/life_records.md](docs/life_records.md) | Korean | Life Records operation, recovery, backup unit, and privacy checks |
| [docs/debug-mode.md](docs/debug-mode.md) | Korean | Debug logging (`log/`) and redacted diagnostic bundle export |
| [docs/fish-audio-tts.md](docs/fish-audio-tts.md) | Korean | Fish Audio TTS setup, storage, and error guide |
| [docs/obsidian_cli_commands.md](docs/obsidian_cli_commands.md) | Korean | Obsidian CLI command reference for `/note` workflows |
| [TESTING.md](TESTING.md) | Korean | Maintained test guide and focused regression groups |

---

## Development & Local Build

### Project Structure

```text
main.py                     PyQt entry point and runtime preload
src/core/app.py             Application composition
src/core/app_*_bootstrap.py Startup helpers for LLM, memory, TTS, and profile
src/core/bridge.py          QWebChannel bridge facade
src/core/bridge_mixins/     Focused bridge feature mixins
src/ai/                     LLM/TTS clients, memory, web search, prompts, goals, mood
src/ui/                     Settings dialogs and desktop UI helpers
assets/web/                 Live2D web runtime (Cubism Core excluded)
assets/live2d_models/       Local-only model directory (model files not included)
scripts/                    Setup and Windows release build scripts
tools/                      Companion character export and validation tools
tests/                      Unit and regression test suite
```

### Lint, Tests & Coverage

CI runs on **Linux** and **Windows** with **Python 3.11**, enforcing an **80%** coverage gate on `src`.

```powershell
pip install -r requirements-dev.txt

# Fast syntax / static check
python -m ruff check . --select E9,F63,F7,F82

# CI-style coverage gate
python -m coverage run --source=src -m pytest -q
python -m coverage report --show-missing --skip-empty --precision=6 --fail-under=80
```

See [TESTING.md](TESTING.md) (Korean) for focused test groups and verification workflows.

### Debug Logging

For troubleshooting, enable `Settings → Behavior → Detection & logs → Debug → Save debug logs` (off by default). ENE writes prompt payloads, LLM/TTS models, latency, and raw errors to `log/` inside the ENE run directory. Because logs may contain conversations and personal data, use the built-in redacted diagnostic export when sharing issues—see [docs/debug-mode.md](docs/debug-mode.md) (Korean).

### Web Runtime Assets & Portable Windows Build

The repository includes the web runtime source and redistributable libraries, **not** Cubism Core. Follow [docs/en/source-only-build.md](docs/en/source-only-build.md) to install Core manually. The command below prepares only the two redistributable libraries and does not download Core:

```powershell
python scripts/setup_web_libs.py
```

Build a portable Windows release locally (includes `ENE.exe`, `assets/icons`, and `assets/web` under `release/`):

```powershell
python -m pip install --upgrade pip
pip install -r requirements-dev.txt
python scripts/build_windows_release.py --version v0.1.0
```

> [!CAUTION]
> The generated ZIP is for **local use only**. Never upload Cubism Core, SDK archives, model files, personal audio, API keys, conversations, settings, or compiled binaries to public repositories or releases.

---

## Roadmap

- Improve first-run onboarding and setup validation.
- Polish packaged desktop releases.
- Add import/export for settings, prompts, profiles, and memory.
- Improve memory controls and migrate Memory 2.0 storage from JSON to SQLite.
- Refine expression selection and proactive conversation timing.
- Expand provider setup guidance.
- Continue trimming large bridge/runtime surfaces where it improves reliability.

---

## Third-Party Licenses

- ENE uses inline Lucide SVG icons for several controls in the web UI, including `paperclip`, `pencil`, and `rotate-ccw`.
- These icons are used directly in the project UI and are not provided through the Forui framework.
- Lucide icons are distributed under the ISC License.
- When redistributing these icon assets or adapted SVG markup, keep the appropriate upstream attribution and license notices for Lucide.
