# NOVA architecture

NOVA is organised as a set of small, independently testable subsystems wired together by a
dependency container. The agent core has no knowledge of hardware or UI; clients (CLI, desktop
UI) are thin adapters over the same orchestrator.

## 1. Layers

```
┌──────────────────────────── Clients ─────────────────────────────┐
│  nova/cli  (voice loop, text REPL)      nova/ui  (PySide6)       │
└───────────────────────────────┬──────────────────────────────────┘
                                │ Orchestrator.handle_text / run_voice_loop
┌───────────────────────────────▼──────────────────────────────────┐
│  Agent core          nova/agent                                  │
│  IntentRouter → Planner → Executor → response → Speaker          │
│  ContextManager · ConfirmationService · EventBus · AgentState    │
└──┬──────────────┬──────────────┬─────────────┬───────────────────┘
   │              │              │             │
┌──▼───┐   ┌──────▼──────┐  ┌────▼─────┐  ┌────▼──────┐
│Memory│   │ToolRegistry │  │   RAG    │  │ LLM       │
│      │   │ + plugins   │  │          │  │ Ollama    │
└──┬───┘   └──────┬──────┘  └────┬─────┘  └────┬──────┘
   │              │              │             │
┌──▼──────────────▼──────────────▼─────────────▼──────┐
│ Storage (SQLite + repositories) · Security · Logging │
└──────────────────────────────────────────────────────┘
┌──────────────────────────────────────────────────────┐
│ Hardware adapters: audio, speech (Whisper), tts       │
└──────────────────────────────────────────────────────┘
```

## 2. Subsystems

| Package | Responsibility | LOCAL / ONLINE |
|---|---|---|
| `nova.app` | `NovaConfig` (pydantic), `Application` lifecycle (preflight, services, shutdown), `Container` (lazy dependency wiring), online detection | LOCAL |
| `nova.audio` | Microphone streams, energy/WebRTC VAD, wake-word listener, `Recorder` (VAD-driven capture), `Playback` (cancellable) | LOCAL |
| `nova.speech` | `Transcriber` over `openai-whisper` / `faster-whisper` / mock; language detection; speaker detection helpers | LOCAL |
| `nova.tts` | `TTSEngine` interface, Piper, pyttsx3, SAPI, mock, null, gTTS; `Speaker` splits streamed text into sentences and plays them with barge-in | LOCAL (gTTS online, opt-in) |
| `nova.llm` | `LLMProvider` interface, `OllamaProvider` (chat, streaming, embeddings, vision images, retries, timeouts), `ModelRouter`, `PromptManager`, structured-output parsing | LOCAL |
| `nova.agent` | Orchestrator, intent router, planner, executor, context compaction, confirmation, reminder scheduler, event bus | LOCAL |
| `nova.memory` | Short-term buffer, long-term semantic memory, embedders (hash / Ollama / sentence-transformers), `VectorIndex` | LOCAL |
| `nova.rag` | Document loaders (PDF, DOCX, TXT, MD, CSV, code), chunker, indexer, retriever, citations | LOCAL |
| `nova.tools` | `Tool` base, `ToolRegistry`, all built-in tools | LOCAL + a few ONLINE |
| `nova.computer` | `AppCatalog` + `DesktopController`, keyboard, mouse, screen | LOCAL |
| `nova.vision` | Screenshot capture, `VisionModel` (llava via Ollama), OCR, image analysis | LOCAL |
| `nova.meeting` | Chunked recorder, transcription, diarization, summarizer, decisions, task extractor, store | LOCAL |
| `nova.plugins` | Manifest validation, loader, registry, examples | LOCAL |
| `nova.security` | `RiskLevel`, `PermissionManager`, confirmation handlers, secrets, `PathGuard`, `CommandGuard` | LOCAL |
| `nova.storage` | SQLite database with migrations, repositories per entity | LOCAL |
| `nova.logging` | JSON logger with secret redaction, audit log, diagnostics (health + latency) | LOCAL |
| `nova.ui` | PySide6 window, components, `ViewModel` state, themes; talks to the agent via `bridge.py` | LOCAL |

## 3. Request lifecycle

```
1. Audio      Recorder waits for speech (VAD), stops on silence/max length      → np.ndarray
2. Speech     Transcriber → text, detected language                              → "Remind me tomorrow to apply"
3. Intent     IntentRouter
                a. control words (stop / yes / no / exit / mode switch)
                b. deterministic rules (time, math, open app, reminders, memory …)
                c. LLM classification → validated Intent{intent, confidence, parameters}
              confidence < 0.6 → CLARIFY ("I think you want … is that right?")
4. Plan       Planner turns the Intent into ToolCall(s) or a chat / RAG / memory route
5. Execute    Executor for each ToolCall:
                validate params (pydantic) → PermissionManager.check →
                ConfirmationService.ask if needed → tool.execute → audit log → diagnostics
6. Respond    deterministic tool output | RAG answer + citations | streamed LLM chat
7. Speak      Speaker plays sentence by sentence; a barge-in watcher listens for "stop"
8. Persist    conversation + messages to SQLite, transcript to transcripts/, auto-remember facts
```

Every stage emits events on the `EventBus` (`LISTENING`, `TRANSCRIPT`, `THINKING`,
`TOOL_START`, `TOOL_END`, `SPEAKING`, `ERROR`, `REMINDER_DUE`, …) which the UI timeline and CLI
subscribe to. Only operational status is emitted, never model reasoning.

## 4. Dependency container

`nova.app.dependency_container.Container` builds every service lazily on first access:

```python
container.config          # NovaConfig
container.db / .repos     # SQLite + repositories
container.llm             # ModelRouter → LLMProvider
container.transcriber     # Whisper engine (loaded on first use)
container.speaker         # TTS + playback
container.recorder        # VAD-driven microphone capture
container.memory          # LongTermMemory
container.rag             # RAGService
container.tools           # ToolRegistry (built-ins + plugins)
container.permissions     # PermissionManager
container.confirmations   # ConfirmationService (pluggable handler)
container.orchestrator    # Orchestrator
container.diagnostics     # Diagnostics
container.events          # EventBus
container.online          # OnlineStatus
container.meeting         # MeetingService
container.vision          # VisionModel
container.plugins         # PluginManager
```

`Container.close()` unloads models, stops audio streams, stops the reminder scheduler and
closes the database. `Application.shutdown()` calls it and is also wired to SIGINT/SIGTERM.

Heavy components (Whisper, Piper, Ollama connections, vision) are created only when first
needed, so `nova --text` starts in well under a second.

## 5. Mock mode

`NovaConfig.mock()` swaps in `MockTranscriber`, `MockLLMProvider`, `MockTTS`, mock audio,
mock wake word and mock weather/search providers. The whole orchestrator, tools, memory, RAG,
meetings and plugins run under mock mode — this is how the test suite and `nova --mock` work.

## 6. Extension points

| Want to add… | Implement | Register |
|---|---|---|
| A tool | subclass `nova.tools.base.Tool` | `nova/tools/builtin.py` or a plugin |
| An LLM provider | `nova.llm.base.LLMProvider` | `ModelRouter` / `LLMConfig.provider` |
| A TTS engine | `nova.tts.engine.TTSEngine` | `nova/tts/factory.py` |
| An STT engine | `nova.speech.transcription.Transcriber` | `nova/speech/whisper_engine.py` factory |
| A wake-word engine | `nova.audio.wake_word.WakeWordEngine` | `WakeWordConfig.engine` |
| A diarizer | object with `diarize(audio, sample_rate) -> segments` | `MeetingService` |
| A UI page | `QWidget` under `nova/ui/desktop/pages/` | `main_window.py` sidebar |
| A client | anything that calls `Orchestrator.handle_text` and subscribes to `EventBus` | — |

## 7. Threading model

* The orchestrator is synchronous and single-flight per request; the CLI runs it on the main
  thread, the UI runs it on a worker thread (`bridge.py`) and marshals events back with Qt signals.
* LLM streaming yields tokens; the `Speaker` consumes sentences on a playback thread and can be
  cancelled from any thread (`Orchestrator.interrupt()`).
* The reminder scheduler and meeting recorder run on daemon threads and publish events.
* SQLite connections are per-thread with WAL mode enabled.

## 8. Data flow for privacy

Audio → memory only. Transcripts → `transcripts/` and `messages` table. Memories → `memories`
table with an embedding blob. Documents → `documents` / `document_chunks` (chunks + vectors; the
original file is referenced by path, not copied). Screenshots → bytes in memory, discarded after
the vision call unless `vision.store_screenshots` is true. Nothing leaves the machine unless an
`OPTIONAL ONLINE` tool is enabled and invoked.
