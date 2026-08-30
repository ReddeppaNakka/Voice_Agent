# Troubleshooting

Start with `nova --diagnostics`. It prints every subsystem's state, the reason when one is
unavailable, latency stats and whether you are in LOCAL or ONLINE mode.

## Startup

**`[!] Local AI model is not running.`**
Ollama is not reachable at `llm.host`. Run `ollama serve` (or start the Ollama desktop app). If it
runs on another machine set `llm.host: http://<ip>:11434`.

**`[!] Model 'mistral' is not pulled.`**
`ollama pull mistral`, or change `llm.model` to a model you already have (`ollama list`).

**`[!] Speech recognition is unavailable: pip install openai-whisper`**
Install Whisper. On Python 3.13+ PyTorch wheels may be missing — use Python 3.10–3.12, or
`pip install faster-whisper` and set `whisper.engine: faster`.

**`[!] Microphone support missing: pip install sounddevice`**
Install it. On Linux you may also need `libportaudio2`.

**Falling back to text mode**
A voice prerequisite failed (see the lines above it). Fix it, or use `nova --text` on purpose.

## Audio

**NOVA never stops listening / cuts me off**
Adjust `vad.threshold` (lower = more sensitive, default 0.01), `vad.silence_timeout` (seconds of
silence that end an utterance) and `vad.min_speech_duration`. `nova --threshold 0.02` tries a
value without editing config. Try `vad.engine: webrtc` (`pip install webrtcvad-wheels`) in noisy
rooms.

**Wrong microphone**
`python -c "import sounddevice as sd; print(sd.query_devices())"` and set `audio.input_device`
to the index or a substring of the name.

**Whisper is slow**
Use a smaller model (`whisper.model: tiny/base`), `faster-whisper` with `compute_type: int8`, or
`whisper.device: cuda` if you have a GPU. The first call also downloads the model.

**Transcription is bad for my accent / Telugu / Hindi**
Use `whisper.model: small` or larger; set `whisper.language` explicitly if `auto` guesses wrong;
add names and jargon to `whisper.initial_prompt`.

## Text-to-speech

**`Piper voice model 'en_US-lessac-medium.onnx' not found`**
Download the `.onnx` and `.onnx.json` files into `data/models/piper/` (see
[installation.md](installation.md#6-piper-tts-local)). Until then NOVA falls back to pyttsx3/SAPI.

**No sound at all**
`tts.engine` may be `none`, or the fallback chain failed — diagnostics shows the TTS state and
reason. Check `audio.output_device`. `nova --tts sapi` on Windows is the most reliable fallback.

**Speech is choppy**
Turn off `tts.sentence_streaming` to speak whole responses, or lower `llm.temperature`; very
short sentences from the model cause many tiny clips.

## Barge-in

"Stop" is detected by a short listen loop while NOVA speaks. If it does not trigger, check that
the microphone is not muted during playback (some headsets do this) and that `vad.threshold` is
not too high.

## Memory and RAG

**"I don't have any documents about that"**
Nothing is indexed, or the folder is outside `security.allowed_paths`. Run
`nova --index <folder>` and check `nova --diagnostics` for the document count.

**Retrieval quality is poor**
Switch `memory.embedding_provider` to `ollama` (`ollama pull nomic-embed-text`) and re-index.

**Memories keep duplicating / never update**
Dedupe uses cosine ≥ 0.92 in the current embedding space; changing the embedder invalidates
old vectors — restart to trigger a lazy re-embed.

## Tools

**"Online tools are unavailable, but local features still work."**
`online.enabled` is false (default) or the connectivity probe failed. Enable with
`nova --online` or `online.enabled: true`.

**"That command isn't in the allowlist."**
Add the executable to `security.shell_allowlist`. Shell metacharacters (`|`, `>`, `&&`) are never
allowed — run one command at a time.

**"Access to '…' is denied by policy." / "outside the allowed folders"**
Extend `security.allowed_paths` (and make sure the path is not under `denied_paths`).

**"I couldn't find an app called …"**
The app catalog does not know it. Add an entry in `nova/computer/applications.py` or through
Settings → Applications with the executable path for your platform.

**Keyboard/mouse does nothing**
`pip install pyautogui pygetwindow`; on macOS grant Accessibility permission; on Wayland
pyautogui is limited.

## Vision

**"The vision model llava isn't installed"** → `ollama pull llava`.
**"Screen capture needs pillow and mss"** → `pip install -e ".[vision]"`.
On macOS grant Screen Recording permission to your terminal.

## Meetings

**Segments are all "Speaker 1"**
`meeting.diarization` is `none`, or the energy diarizer could not separate speakers (single
mic, similar voices). Try `pyannote`.

**Memory errors during long meetings**
Lower `meeting.segment_seconds` and use a smaller Whisper model; chunks are transcribed while
recording continues, so a slow model backs up the queue.

## Desktop UI

**`nova --ui` fails to import** → `pip install PySide6`.
**UI freezes while thinking** → should not happen; the agent runs on a worker thread. Report
with the log file from `data/logs/`.

## Database

**`database is locked`** — another NOVA instance is running. Close it. The DB uses WAL mode, so
short overlaps are fine, but two long-running instances are not supported.

**Reset everything** — stop NOVA and delete `data/nova.db` (memories, tasks, meetings and the
document index are lost; documents themselves are untouched).

## Logs

`data/logs/nova.log` (JSON lines) — set `logging.level: DEBUG` or run `nova -v` for detail.
Secrets are redacted. Include the relevant lines when reporting an issue.
