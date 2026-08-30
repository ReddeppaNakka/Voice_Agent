# Installation

NOVA is layered: the core is pure Python and runs offline with no models; each capability adds
its own optional dependency group. Install only what your machine supports.

## 1. Prerequisites

* Python 3.10 – 3.12 (recommended; PyTorch/Whisper wheels lag on the newest Python)
* [Ollama](https://ollama.com) installed and running
* `ffmpeg` on PATH (for `openai-whisper`)
* A microphone and speakers for voice mode

## 2. Core

```bash
git clone <repo> Voice_Agent
cd Voice_Agent
python -m venv .venv
.venv\Scripts\activate           # Windows
# source .venv/bin/activate      # macOS / Linux
pip install -e .
nova --mock --say "what time is it"    # smoke test, no hardware or models needed
```

## 3. Dependency groups

| Group | Installs | Enables |
|---|---|---|
| `audio` | sounddevice | microphone + speakers |
| `stt` | openai-whisper | speech recognition (`whisper.engine: openai`) |
| `stt-fast` | faster-whisper | faster CPU/GPU recognition (`whisper.engine: faster`) |
| `tts` | piper-tts, pyttsx3 | local text-to-speech |
| `vad` / `meeting` | webrtcvad-wheels | WebRTC VAD (`vad.engine: webrtc`) |
| `rag` | pypdf, python-docx | PDF/DOCX loading for the file assistant and RAG |
| `vision` | pillow, mss | screenshots and image tools |
| `computer` | pyautogui, pygetwindow, psutil | window control, keyboard/mouse, system info |
| `browser` | playwright | browser automation (`playwright install chromium` afterwards) |
| `ui` | PySide6 | desktop UI |
| `online` | gTTS | ONLINE text-to-speech (never default) |
| `dev` | pytest, ruff, mypy | development |
| `all` | everything local | |

```bash
pip install -e ".[audio,stt,tts,rag,vision,computer,ui]"
```

## 4. Ollama

```bash
ollama pull mistral            # default chat model
ollama pull llava              # vision (optional)
ollama pull nomic-embed-text   # embeddings (optional; memory.embedding_provider: ollama)
ollama serve                   # usually started automatically by the desktop app
```

Change the model with `llm.model` in `config.yaml`, `NOVA_LLM__MODEL=llama3`, or `--model`.
If Ollama runs elsewhere set `llm.host`.

## 5. Whisper

```bash
winget install ffmpeg          # Windows  |  brew install ffmpeg  |  sudo apt install ffmpeg
pip install openai-whisper     # PyTorch is pulled in automatically
```

* Choose the model with `whisper.model` (`tiny`, `base`, `small`, `medium`, `large`, `large-v3`).
  `base` is a good CPU default; `small` is noticeably better for Indian-English and code-mixed speech.
* `whisper.device: cuda` forces GPU; `auto` picks CUDA when available.
* `faster-whisper` is 2–4× faster on CPU: `pip install faster-whisper`, then
  `whisper.engine: faster` and `whisper.compute_type: int8`.
* The model downloads on first use to the Whisper cache directory.

## 6. Piper TTS (local)

```bash
pip install piper-tts
```

Download a voice from <https://github.com/rhasspy/piper/blob/master/VOICES.md>. You need both
files, e.g.

```
data/models/piper/en_US-lessac-medium.onnx
data/models/piper/en_US-lessac-medium.onnx.json
```

Set `tts.voice` to the file stem and optionally `tts.piper_model_dir` to another folder. If the
`piper` Python package is unavailable NOVA also accepts a `piper` executable on PATH.

**Fallbacks.** If Piper cannot start, the factory tries `pyttsx3` and then Windows SAPI, logs the
reason, and reports it in diagnostics. `tts.engine: none` disables speech; `gtts` uses Google's
online service and is only used when you set it explicitly.

Other useful voices: `en_GB-alan-medium`, `en_US-amy-medium`, `hi_IN-*` for Hindi (see the list).

## 7. Vision

```bash
pip install -e ".[vision]"
ollama pull llava              # or bakllava, llava-phi3, minicpm-v; set llm.vision_model
```

Optional OCR: install the Tesseract binary, `pip install pytesseract`, and set
`vision.ocr_engine: tesseract`.

## 8. Computer control and browser

```bash
pip install -e ".[computer]"
pip install -e ".[browser]"
playwright install chromium
```

On macOS, grant the terminal *Accessibility* and *Screen Recording* permissions for keyboard,
mouse and screenshot features.

## 9. Desktop UI

```bash
pip install -e ".[ui]"
nova --ui
```

## 10. Meeting mode

Works out of the box with Whisper and the energy-based diarizer. For neural diarization install
`pyannote.audio` (requires a Hugging Face token and model licence) and set
`meeting.diarization: pyannote`.

## 11. Online tools (optional)

No extra packages are needed — `httpx` is part of the core. Enable with `online.enabled: true`
or `nova --online`. Set `GITHUB_TOKEN` for GitHub, and the `NOVA_EMAIL_*` / `NOVA_SMTP_HOST`
variables for IMAP/SMTP mail.

## 12. Verify

```bash
nova --diagnostics
```

You should see each subsystem `ready` (or `disabled` for optional ones you skipped) and a
LOCAL MODE / ONLINE line at the bottom.
