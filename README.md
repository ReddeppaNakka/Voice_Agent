# NOVA

> **Your voice. Your data. Your agent.**

NOVA is a privacy-first, fully local, multimodal AI voice agent. It listens, understands,
remembers, sees, reasons through tools, and safely performs real-world tasks on your computer —
with every byte of audio, memory and documents staying on your machine unless you explicitly
turn an online tool on.

```
Voice → Understanding → Action
```

not merely *voice → chat*.

| | |
|---|---|
| **Speech** | Whisper (local), VAD, wake word, barge-in |
| **Reasoning** | Ollama (any local model), structured intents, deterministic fast paths |
| **Voice** | Piper neural TTS (local), sentence-level streaming |
| **Memory** | Short-term context + persistent semantic long-term memory (SQLite) |
| **Documents** | Local RAG over PDF / DOCX / TXT / MD / CSV / code with citations |
| **Productivity** | Tasks, reminders, notes, calendar, daily briefing |
| **Computer** | App control, keyboard/mouse, guarded shell, browser automation, file assistant |
| **Meetings** | Record → transcribe → diarize → summary, decisions, action items |
| **Vision** | Screen and image understanding through local VLMs (llava), optional OCR |
| **Safety** | LOW/MEDIUM/HIGH/CRITICAL risk levels, confirmation flows, path & command sandbox, audit log |
| **Extensibility** | Plugin system, provider interfaces, event bus |
| **Clients** | CLI, text REPL, PySide6 desktop UI — same backend |

---

## Table of contents

1. [Architecture](#architecture)
2. [Features](#features)
3. [System requirements](#system-requirements)
4. [Installation](#installation)
5. [Configuration](#configuration)
6. [Running NOVA](#running-nova)
7. [The desktop UI](#the-desktop-ui)
8. [Project structure](#project-structure)
9. [Security](#security)
10. [Privacy](#privacy)
11. [Plugin development](#plugin-development)
12. [Testing](#testing)
13. [Troubleshooting](#troubleshooting)
14. [Roadmap](#roadmap)
15. [Documentation](#documentation)

---

## Architecture

```mermaid
flowchart TD
    subgraph AUDIO_IN["Audio (LOCAL)"]
        MIC[Microphone] --> VAD[Voice Activity Detection]
        VAD --> WW[Wake Word]
    end

    WW --> STT[Whisper<br/>speech to text]

    subgraph AGENT["Agent core (LOCAL)"]
        STT --> IR[Intent Router<br/>rules first, LLM second]
        IR --> PL[Planner]
        PL --> EX[Executor<br/>permissions / confirmation / audit]
        EX --> TOOLS[Tool Registry]
        MEM[(Memory<br/>short + long term)] --> CTX[Context Manager<br/>history compaction]
        RAG[(Local RAG<br/>documents + citations)] --> CTX
        CTX --> LLM[Ollama<br/>local LLM, streaming]
        TOOLS --> LLM
    end

    LLM --> TTS[Piper TTS<br/>sentence streaming]
    TTS --> SPK[Speaker]
    SPK -. barge-in: stop .-> IR

    subgraph OPTIONAL["Optional subsystems"]
        VIS[Vision<br/>screenshot / image / OCR / llava]
        COMP[Computer control<br/>apps / input / guarded shell / browser]
        MEET[Meeting intelligence<br/>diarization / summary / tasks]
        PLUG[Plugins]
        NET[OPTIONAL ONLINE<br/>web search / weather / news / GitHub]
    end

    TOOLS --> VIS
    TOOLS --> COMP
    TOOLS --> MEET
    TOOLS --> PLUG
    TOOLS -. only when online.enabled .-> NET

    subgraph CLIENTS["Clients"]
        CLI[CLI / text REPL]
        UI[PySide6 desktop UI]
    end
    CLI --> AGENT
    UI --> AGENT
```

**Design principles**

* **Deterministic before generative.** The clock, calculator, app launcher, task manager and date
  parser are rule-based; the LLM is consulted only when reasoning is genuinely needed.
* **The LLM never executes anything.** It produces a structured `Intent` that is validated by
  pydantic, turned into tool calls by the planner, and gated by the permission system before the
  executor runs a tool.
* **Everything is a tool.** Core capabilities and plugins share one `Tool` contract
  (`name`, `description`, `input_model`, `risk_level`, `run()`), one registry, one audit path.
* **LOCAL vs OPTIONAL ONLINE** is a first-class distinction in code, config, logs and UI.
* **Clients are thin.** The CLI and desktop UI both talk to the same `Container` /
  `Orchestrator`; a web or mobile client could do the same.

See [docs/architecture.md](docs/architecture.md) for a full walkthrough.

---

## Features

### Voice
* Voice activity detection (energy-based, or WebRTC VAD) with configurable silence timeout,
  minimum speech duration and maximum recording length.
* Wake-word passive mode (`hey nova`, `nova`, `jarvis`, or your own words) with fuzzy matching.
* Whisper (`openai-whisper` or `faster-whisper`), any model size, automatic language detection,
  code-mixed speech (Telugu/Hindi/Tamil + English) handled without forced translation.
* Local TTS through Piper with automatic fallback to `pyttsx3` / Windows SAPI. gTTS is kept
  only as an explicit, clearly-labelled **online** option.
* Streaming: sentences are spoken as the model generates them.
* Barge-in: say *stop*, *cancel*, *wait* or *pause* and playback halts immediately.

### Understanding
* Intent router with deterministic fast paths and LLM classification into validated JSON.
* Confidence handling — low-confidence extractions ask *"Did you mean…?"* instead of guessing.
* Agent modes: `general`, `developer`, `study`, `job`, `meeting`, `productivity`, `computer`, `vision`.
* Context compaction so long conversations fit within the model's context window.

### Memory
* Short-term conversation state, persisted conversations and messages.
* Long-term semantic memory with importance, categories, deduplication and user control
  (*"remember that…"*, *"what do you remember about me?"*, *"forget that"*).
* Local embeddings: hash-based (zero dependencies), Ollama, or sentence-transformers.

### Productivity
* Tasks with priority, due date, status, assignee and source.
* Reminders with natural dates (*tomorrow evening*, *in 30 minutes*, *next Monday*, *repu*, *kal*),
  announced by voice when due.
* Notes, local calendar, daily briefing.

### Documents & files
* Sandboxed file assistant: find, list, read, summarise, open, create and delete (with confirmation).
* Local RAG: PDF, DOCX, TXT, Markdown, CSV and source code, chunked and embedded into SQLite,
  answers with source citations.

### Computer control
* Open/close/focus applications from a curated catalog (never arbitrary commands).
* Keyboard, mouse and hotkeys through `pyautogui` (MEDIUM risk).
* Guarded shell: allowlisted executables only, no shell interpretation, dangerous patterns blocked,
  HIGH risk → confirmation.
* Browser automation with Playwright: open, search, read, fill forms.
* Screen capture on demand — never in the background.

### Meeting intelligence
* *"Start meeting"* → chunked recording → transcription → speaker labelling
  (energy-based or pyannote) → executive summary, participants, topics, decisions, risks, blockers.
* Action-item extraction handles direct assignment, self-commitment, implicit ownership and
  code-mixed statements; unclear ownership is returned as **Needs Confirmation**.
* Speakers can be mapped to known people (`Speaker 1 → Reddy`) and the mapping persists.

### Vision
* *"What's on my screen?"*, *"Explain this error"*, *"What does this chart show?"* through a local
  vision model (`llava` by default) and optional Tesseract OCR.

### Online (optional, off by default)
* Web search (DuckDuckGo), weather (Open-Meteo), RSS news, GitHub. Results are labelled ONLINE;
  failures are reported honestly and never faked.

### Operations
* Structured JSON logs, audit log of every tool execution with risk and approval.
* Diagnostics panel with subsystem health and latency percentiles.
* Mock engines for every heavy component so the whole agent runs in CI with no hardware.

---

## System requirements

| Component | Requirement |
|---|---|
| OS | Windows 10/11, macOS, Linux |
| Python | 3.10 – 3.12 (3.13+ works for the core; PyTorch/Whisper wheels may lag) |
| Ollama | Any recent release, running locally |
| RAM | 8 GB minimum (`mistral` + `whisper base`), 16 GB recommended |
| GPU | Optional. CUDA is used automatically by Whisper and Ollama when present |
| ffmpeg | Required by `openai-whisper` |
| Microphone / speakers | For voice mode (text mode works without them) |

---

## Installation

```bash
git clone <your fork> Voice_Agent
cd Voice_Agent
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # macOS / Linux

pip install -e .                  # core (offline, pure Python)
pip install -e ".[audio,stt,tts,rag,vision,computer,ui]"   # the full local experience
```

Or install everything from `requirements.txt`.

### Ollama

```bash
ollama pull mistral               # default chat model — or llama3, qwen2.5, gemma2, phi3 …
ollama pull llava                 # optional: vision
ollama pull nomic-embed-text      # optional: better embeddings for memory/RAG
ollama serve
```

### Whisper

```bash
winget install ffmpeg             # Windows; brew install ffmpeg / apt install ffmpeg elsewhere
pip install openai-whisper        # or: pip install faster-whisper   (set whisper.engine: faster)
```

The model (`tiny` … `large-v3`) downloads on first use.

### Piper TTS

```bash
pip install piper-tts
```

Download a voice (`.onnx` **and** `.onnx.json`) from the
[Piper voices list](https://github.com/rhasspy/piper/blob/master/VOICES.md) into
`data/models/piper/`, e.g. `en_US-lessac-medium.onnx`. If no voice is found NOVA falls back to
`pyttsx3` / SAPI automatically and tells you why.

### Optional extras

```bash
pip install -e ".[browser]" && playwright install chromium    # browser agent
pip install webrtcvad-wheels                                    # better VAD (vad.engine: webrtc)
pip install pytesseract                                         # OCR (+ Tesseract binary)
pip install -e ".[online]"                                      # gTTS — ONLINE, not default
```

Full details: [docs/installation.md](docs/installation.md).

---

## Configuration

Precedence (later wins): built-in defaults → `config.yaml` → `.env` → `NOVA_<SECTION>__<FIELD>`
environment variables → CLI flags.

```bash
cp config.example.yaml config.yaml
cp .env.example .env
nova --config             # print the effective configuration
```

```yaml
llm:      { model: llama3, host: http://localhost:11434 }
whisper:  { model: small, language: auto }
tts:      { engine: piper, voice: en_US-lessac-medium }
wake_word: { enabled: true, words: [hey nova, jarvis] }
security: { confirm_from_risk: HIGH }
online:   { enabled: false }          # flip to true to allow web search / weather / news
```

Every option is documented in [docs/configuration.md](docs/configuration.md).

---

## Running NOVA

```bash
nova                               # voice conversation (VAD, local TTS)
nova --text                        # text REPL, no microphone needed
nova --say "what time is it"       # one request, then exit
nova --ui                          # desktop UI
nova --mode meeting                # start in a mode
nova --wake-word                   # passive mode until "hey nova"
nova --online                      # allow online tools for this run
nova --diagnostics                 # health, latency and tool report
nova --list-tools
nova --index ~/Documents           # index a folder for local RAG
nova --new-plugin my_plugin        # scaffold a plugin
nova --mock                        # run with mock engines (no hardware, models or network)
```

`python -m nova` is equivalent to `nova`. The original CLI keeps working unchanged:

```bash
python voice_agent.py
python voice_agent.py --model llama3 --whisper small
python voice_agent.py --duration 5 --once
python voice_agent.py --no-tts
```

Say **exit** to quit. Transcripts are still written to `transcripts/`.

### Things to try

```
"What time is it?"                          → deterministic clock, no LLM
"What's 25 times 91?"                       → calculator
"Open VS Code."                             → desktop tool, permission check, launch
"Remember that my API deployment is Friday" → long-term memory + reminder offer
"What projects are in my resume?"           → local RAG with citations
"Remind me in 30 minutes to stretch."       → reminder announced by voice
"Start meeting."  …  "Stop meeting."        → transcript, summary, action items
"What's on my screen?"                      → screenshot → llava → spoken answer
"Delete everything in Downloads."           → HIGH risk: impact shown, explicit confirmation
"Stop."  (while NOVA is talking)            → immediate barge-in
"Give me my morning briefing."              → tasks + calendar + reminders + notes
```

---

## The desktop UI

`nova --ui` launches a PySide6 application with a dashboard, conversation view, memory manager,
tasks, meetings, documents, plugins, settings and a diagnostics page.

```
┌────────────────────────────────────────────────────┐
│ NOVA                               ● LOCAL MODE     │
├───────────────┬────────────────────────────────────┤
│ Dashboard     │          Voice area                │
│ Conversations │              ◉                     │
│ Memory        │        Listening…                  │
│ Tasks         │                                    │
│ Meetings      │────────────────────────────────────│
│ Documents     │ 🎙 Listening → 📝 Transcribing →    │
│ Plugins       │ 🧠 Understanding → 🔧 Tool → 🔊     │
│ Settings      │────────────────────────────────────│
│ Diagnostics   │ You:  Open my project              │
│               │ NOVA: Opening Task Manager…        │
└───────────────┴────────────────────────────────────┘
```

The top bar shows the current mode, model, LOCAL / ONLINE state and system health. The timeline
shows only safe operational status — never hidden reasoning. Risky actions open a confirmation
dialog with the exact impact.

*Screenshots: `docs/images/dashboard.png`, `docs/images/meeting.png`, `docs/images/diagnostics.png`
(placeholders — add your own).*

---

## Project structure

```
nova/
├── app/          config, lifecycle, dependency container, online detection
├── audio/        microphone, VAD, wake word, recorder, playback
├── speech/       Whisper engine, language detection, transcription, speaker detection
├── tts/          Piper, pyttsx3, SAPI, gTTS(online), mock; sentence-streaming speaker
├── llm/          LLMProvider interface, Ollama client, model router, prompts, streaming, structured output
├── agent/        orchestrator, intent router, planner, executor, context manager, confirmation, events
├── memory/       short-term, long-term, embeddings, vector retrieval
├── rag/          loaders, chunker, indexer, retriever, citations, service
├── tools/        Tool base + registry and every built-in tool
├── computer/     desktop apps catalog, keyboard, mouse, screen
├── vision/       screenshot, vision model, OCR, image analysis
├── meeting/      recorder, transcription, diarization, summarizer, decisions, task extractor, store
├── plugins/      plugin base, manifest, loader, registry, examples
├── security/     risk levels, permissions, confirmation, secrets, sandbox (paths + commands)
├── storage/      SQLite database, migrations, repositories
├── logging/      structured logger, audit log, diagnostics
├── ui/           PySide6 desktop app, components, view-model state, themes
└── cli/          command line interface
tests/            unit · agent · audio · tools · security · integration
docs/             architecture, installation, configuration, tools, memory, rag, meeting-mode, vision, plugins, security, troubleshooting, development
legacy/           the original proof of concept, kept for reference
data/             nova.db, logs, documents, meetings, embeddings, cache, models (git-ignored)
transcripts/      conversation transcripts (git-ignored)
```

---

## Security

* **Risk levels** — every tool declares `LOW`, `MEDIUM`, `HIGH` or `CRITICAL`; tools can raise
  their effective risk per call (reading a file is LOW, deleting is HIGH).
* **Confirmation** — anything at or above `security.confirm_from_risk` (default HIGH) requires an
  explicit yes; CRITICAL always does. Voice, stdin and UI confirmation handlers are provided.
* **Path sandbox** — `PathGuard` resolves every path and rejects anything outside
  `security.allowed_paths` or inside `security.denied_paths` (`~/.ssh`, `~/.aws`, … by default).
* **Command sandbox** — `CommandGuard` allows only allowlisted executables, runs them without a
  shell, blocks pipes, redirection, `rm -rf`, `format`, `shutdown`, and enforces a timeout.
* **Structured everything** — LLM output is parsed into pydantic models; malformed output is
  rejected, never executed.
* **Secrets** — read from environment variables only, never logged, never committed
  (`.env.example` documents the names).
* **Audit log** — timestamp, request, tool, risk, approval and result for every execution.

Details: [docs/security.md](docs/security.md).

---

## Privacy

By default:

| Data | Where it lives |
|---|---|
| Microphone audio | Processed in memory, **not stored** (`logging.store_audio: false`) |
| Screenshots | Captured only on request, **not stored** (`vision.store_screenshots: false`) |
| Conversations, memories, tasks, notes, meetings | `data/nova.db` (SQLite, local) |
| Document index | `data/nova.db` — the documents themselves are never copied or uploaded |
| Transcripts | `transcripts/` |
| Logs | `data/logs/`, secrets redacted |

Nothing contacts the internet unless `online.enabled` is true, and even then only the online
tools do (web search, weather, news, GitHub, IMAP/SMTP email, gTTS). The UI and CLI always show
whether you are in **LOCAL MODE** or have **ONLINE TOOLS AVAILABLE**.

---

## Plugin development

```bash
nova --new-plugin spotify
```

A plugin is a directory with a `plugin.yaml` manifest and a `plugin.py` that returns `Tool`
instances. The loader validates the manifest, enforces that tools are never less risky than the
manifest declares, and requires online tools to declare the `network` permission. No core code
changes are needed. Guide: [docs/plugins.md](docs/plugins.md).

---

## Testing

```bash
pip install -e ".[dev]"
pytest                       # ~160 tests, all run with mock engines — no hardware or network
pytest tests/security        # sandbox, dangerous commands, path traversal, permission bypass
pytest tests/integration     # meeting → task extraction, agent → tool → response
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| *Local AI model is not running* | `ollama serve`, then `ollama pull <model>` |
| *Speech recognition is unavailable* | `pip install openai-whisper` and make sure `ffmpeg` is on PATH |
| *Piper voice model not found* | Download `<voice>.onnx` + `.onnx.json` into `data/models/piper/` |
| *Microphone support missing* | `pip install sounddevice` |
| NOVA drops into text mode | A preflight issue was found; read the `[!]` lines above the prompt |
| Online tools say unavailable | `online.enabled` is false, or no internet |
| UI won't start | `pip install PySide6` |

More: [docs/troubleshooting.md](docs/troubleshooting.md).

---

## Roadmap

* openWakeWord / Porcupine engine for lower-latency wake detection
* Google Calendar / Outlook providers behind the existing calendar abstraction
* Streaming Whisper for partial transcripts while you speak
* Web client on the same orchestrator API
* Packaged installers (PyInstaller / MSIX)
* On-device speaker embedding for persistent speaker identification

---

## Documentation

| | |
|---|---|
| [architecture.md](docs/architecture.md) | Subsystems, request lifecycle, extension points |
| [installation.md](docs/installation.md) | Step-by-step setup for every component |
| [configuration.md](docs/configuration.md) | Every setting with defaults |
| [tools.md](docs/tools.md) | Built-in tools, risk levels, example utterances |
| [memory.md](docs/memory.md) | Short/long-term memory, embeddings, user control |
| [rag.md](docs/rag.md) | Document indexing and cited answers |
| [meeting-mode.md](docs/meeting-mode.md) | Recording, diarization, summaries, action items |
| [vision.md](docs/vision.md) | Screen and image understanding |
| [plugins.md](docs/plugins.md) | Writing plugins |
| [security.md](docs/security.md) | Risk model, sandboxing, audit |
| [troubleshooting.md](docs/troubleshooting.md) | Common problems |
| [development.md](docs/development.md) | Code layout, conventions, adding tools/providers |

---

MIT License. Built with Ollama, Whisper, Piper, PySide6 and a lot of local compute.
