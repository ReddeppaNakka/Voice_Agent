# Development

## Setup

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"          # core + pytest, ruff, mypy
pytest                           # all tests run under mock engines — no models, mic or network
ruff check nova tests
mypy nova
```

`nova --mock --text` gives you the whole agent with mock STT/LLM/TTS for quick manual checks;
the mock LLM answers intent-classification prompts with sensible JSON and echoes chat.

## Repository layout

```
nova/app          config, lifecycle, container      ← wiring only, no business logic
nova/agent        orchestrator, router, planner, executor, context, confirmation, events
nova/tools        Tool base, registry, built-ins    ← most features live here
nova/security     risk, permissions, sandbox, secrets
nova/storage      database, migrations, repositories ← the only place with SQL
nova/memory nova/rag nova/meeting nova/vision nova/computer nova/plugins
nova/audio nova/speech nova/tts nova/llm            ← hardware/model adapters
nova/ui nova/cli                                     ← clients
tests/            mirrors the package layout
```

Rules of thumb:

* Business logic never imports Qt, sounddevice or Whisper directly; it goes through the
  container so mocks can replace them.
* SQL lives in `nova/storage/repositories`. Add a migration to `MIGRATIONS` for schema changes;
  never edit an existing migration.
* No global mutable state. Everything is constructed by `Container`.
* Heavy imports are lazy (inside functions) and optional dependencies fail with a friendly
  message, not an `ImportError` at startup.
* Voice output must be short: `ToolResult.output` is spoken verbatim.

## Adding a tool

1. Create `nova/tools/<name>.py` with a pydantic input model and a `Tool` subclass
   (see [tools.md](tools.md#the-tool-contract)).
2. Set `risk_level`, `requires_online`, `modes`, `examples`. Override `effective_risk` if risk
   depends on the parameters.
3. Register it in `nova/tools/builtin.py::register_builtin_tools`.
4. If the router should pick it deterministically, add a rule in
   `nova/agent/intent_router.py` (keep rules precise; the LLM classifier handles the long tail
   and uses `description` + `examples`).
5. Add `tests/tools/test_<name>.py` using the `container` fixture from `tests/tools/conftest.py`.
6. Document it in `docs/tools.md`.

## Adding an LLM provider

Implement `nova.llm.base.LLMProvider`:

```python
class LLMProvider(Protocol):
    def is_available(self) -> bool: ...
    def list_models(self) -> list[str]: ...
    def chat(self, messages: list[ChatMessage], model: str, **opts) -> str: ...
    def stream(self, messages: list[ChatMessage], model: str, **opts) -> Iterator[str]: ...
    def embed(self, texts: list[str], model: str) -> list[list[float]]: ...
```

Add a branch in `ModelRouter`'s provider factory and a literal to `LLMConfig.provider`. Vision
support means honouring `ChatMessage.images` (base64).

## Adding a TTS or STT engine

* TTS: subclass `nova.tts.engine.TTSEngine` (`synthesize(text) -> AudioClip`), add a builder in
  `nova/tts/factory.py`, and a literal to `TTSConfig.engine`.
* STT: implement `nova.speech.transcription.Transcriber` (`transcribe(audio, sample_rate, language) -> Transcript`)
  and extend the factory in `nova/speech/whisper_engine.py`.

## Events

`nova.agent.events.EventBus` is the only channel from the core to clients. Publish with
`events.publish(EventType.TOOL_START, tool=name)`; never call UI code from the core. Add new
`EventType` members rather than overloading payloads.

## UI

`nova/ui/desktop/bridge.py` owns the worker thread and converts `EventBus` events into Qt
signals; `nova/ui/state/view_model.py` is plain Python (tested without Qt). Pages under
`nova/ui/desktop/pages/` read from the view-model and call the bridge — they never touch the
container directly. Styling comes from `nova/ui/themes/tokens.py` + `stylesheets.py`; avoid
inline colours.

## Tests

| Folder | Covers |
|---|---|
| `tests/unit` | config, logging, database, memory, RAG, plugins, view-model |
| `tests/agent` | intent routing, orchestrator flows, modes, barge-in, confirmation |
| `tests/audio` | VAD, recorder, wake word, speaker, speech factory |
| `tests/tools` | every built-in tool, date parsing, online tools with mock providers |
| `tests/security` | sandbox, dangerous commands, permission bypass, malformed LLM output |
| `tests/integration` | meeting → diarization → summary → tasks |

Use `NovaConfig.mock()` and `build_application(mock=True, in_memory_db=True)`; never require a
model or a device in a test. Mark anything that truly needs hardware with `@pytest.mark.hardware`
and skip by default.

## Style

* Python 3.10+, type hints everywhere, `from __future__ import annotations`.
* `ruff` with line length 120; docstrings on modules and public classes; comments only where the
  *why* is not obvious.
* Exceptions: raise specific classes (`SandboxViolation`, `TTSUnavailable`, `VisionUnavailable`,
  `LLMUnavailable`), catch at the tool/orchestrator boundary and convert to user-facing text.
* Logging via `nova.logging.logger.get_logger(__name__)`; never log secrets or raw audio.

## Release checklist

1. `pytest` green, `ruff` clean.
2. `nova --mock --diagnostics` and `nova --diagnostics` on a real machine.
3. Walk the acceptance scenarios in the README ("Things to try").
4. Update `nova/__init__.py::__version__`, `pyproject.toml`, and the docs.
