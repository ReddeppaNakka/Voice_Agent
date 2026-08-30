# Configuration

All settings live in one pydantic model, `nova.app.config.NovaConfig`. Resolution order
(later overrides earlier):

1. Built-in defaults
2. `config.yaml` in the project root (or `--config-file PATH`)
3. `.env` in the project root
4. Environment variables `NOVA_<SECTION>__<FIELD>` — e.g. `NOVA_LLM__MODEL=llama3`,
   `NOVA_WAKE_WORD__ENABLED=true`, `NOVA_MODE=developer`
5. CLI flags (`--model`, `--whisper`, `--lang`, `--threshold`, `--no-tts`, `--tts`, `--mode`,
   `--wake-word`, `--online`, `--verbose`)

`nova --config` prints the effective configuration; `nova --mock --config` prints a template of
every key. Lists in environment variables are comma separated.

Each section is tagged **LOCAL** or **OPTIONAL ONLINE**.

## `mode`

`general` (default) | `developer` | `study` | `job` | `meeting` | `productivity` | `computer` | `vision`.
Modes bias the intent router, the system prompt and which tools are offered; they can also be
switched by voice ("switch to developer mode").

## `paths` — LOCAL

| Key | Default | |
|---|---|---|
| `data_dir` | `<project>/data` | database, logs, documents, meetings, embeddings, cache, models |
| `transcripts_dir` | `<project>/transcripts` | plain-text conversation transcripts |
| `plugins_dir` | `<project>/plugins` | user plugins |

## `audio` — LOCAL

| Key | Default | |
|---|---|---|
| `sample_rate` | 16000 | Whisper's native rate |
| `channels` | 1 | |
| `chunk_ms` | 30 | VAD frame size |
| `input_device` / `output_device` | null | sounddevice index or name substring |
| `backend` | `sounddevice` | `sounddevice` or `mock` |

## `vad` — LOCAL

| Key | Default | |
|---|---|---|
| `enabled` | true | false = fixed-duration recording only |
| `engine` | `energy` | `energy` (no deps) or `webrtc` |
| `threshold` | 0.01 | RMS threshold for the energy VAD |
| `silence_timeout` | 1.2 s | silence that ends an utterance |
| `max_recording_seconds` | 30 | hard cap |
| `min_speech_duration` | 0.3 s | shorter bursts are ignored as noise |
| `pre_roll_ms` | 300 | audio kept from before speech start |

## `wake_word` — LOCAL

| Key | Default | |
|---|---|---|
| `enabled` | false | passive mode: listen only for the wake word |
| `words` | `[hey nova, nova]` | any phrases; fuzzy matched |
| `engine` | `whisper` | `whisper` (transcribe short clips), `openwakeword`, `mock` |
| `passive_mode` | true | false = wake word is optional, commands always processed |
| `active_timeout_seconds` | 20 | return to passive mode after this much silence |

## `whisper` — LOCAL

| Key | Default | |
|---|---|---|
| `engine` | `openai` | `openai`, `faster`, `mock` |
| `model` | `base` | `tiny` … `large-v3` |
| `language` | `auto` | ISO code (`en`, `te`, `hi`, `ta`) or `auto` |
| `device` | `auto` | `auto`, `cpu`, `cuda` |
| `compute_type` | `int8` | faster-whisper only |
| `temperature` | 0.0 | |
| `beam_size` | 5 | |
| `initial_prompt` | null | vocabulary hint, e.g. names or product terms |

## `tts` — LOCAL (gTTS is ONLINE)

| Key | Default | |
|---|---|---|
| `engine` | `piper` | `piper`, `pyttsx3`, `sapi`, `gtts` (ONLINE), `mock`, `none` |
| `voice` | `en_US-lessac-medium` | Piper voice stem, or a voice name for pyttsx3/SAPI |
| `piper_model_dir` | `data/models/piper` | |
| `speed` | 1.0 | |
| `sentence_streaming` | true | start speaking as sentences arrive |

## `llm` — LOCAL

| Key | Default | |
|---|---|---|
| `provider` | `ollama` | `ollama` or `mock` |
| `model` | `mistral` | any pulled Ollama model |
| `vision_model` | `llava` | |
| `embedding_model` | `nomic-embed-text` | used when `memory.embedding_provider: ollama` |
| `host` | `http://localhost:11434` | |
| `timeout_seconds` | 120 | |
| `retries` | 2 | |
| `temperature` | 0.4 | |
| `num_ctx` | 4096 | context window requested from Ollama |
| `max_history_messages` | 20 | |
| `context_token_budget` | 3000 | history is compacted to fit this |
| `keep_alive` | `10m` | how long Ollama keeps the model loaded |

## `memory` — LOCAL

| Key | Default | |
|---|---|---|
| `enabled` | true | |
| `embedding_provider` | `hash` | `hash` (no model), `ollama`, `sentence-transformers` |
| `embedding_dimensions` | 256 | hash embedder only |
| `max_short_term_messages` | 30 | |
| `retrieval_top_k` | 5 | |
| `min_similarity` | 0.25 | |

## `rag` — LOCAL

| Key | Default | |
|---|---|---|
| `enabled` | true | |
| `chunk_size` / `chunk_overlap` | 800 / 120 chars | |
| `top_k` | 4 | |
| `min_score` | 0.15 | |
| `extra_document_dirs` | `[]` | folders indexed by `nova --index` with no argument, and searched by "find my resume" |

## `security` — LOCAL

| Key | Default | |
|---|---|---|
| `confirm_from_risk` | `HIGH` | ask before actions at or above this level (CRITICAL always asks) |
| `allowed_paths` | `[~]` | the filesystem sandbox |
| `denied_paths` | `~/.ssh, ~/.gnupg, ~/.aws` | never accessible, even inside allowed paths |
| `shell_allowlist` | git, python, pip, pytest, ls, dir, cat, type, echo, node, npm, ollama, where, which, pwd | executables the shell tool may run |
| `disabled_tools` | `[]` | tool names to remove entirely |
| `max_shell_timeout` | 60 s | |

## `online` — OPTIONAL ONLINE

| Key | Default | |
|---|---|---|
| `enabled` | false | master switch for every internet tool |
| `check_url` | Google 204 endpoint | connectivity probe |
| `weather_provider` | `open-meteo` | or `mock` |
| `default_location` | `""` | city used when you don't say one |
| `search_provider` | `duckduckgo` | or `mock` |
| `news_feeds` | HN, BBC Technology | any RSS URLs |
| `github_token_env` | `GITHUB_TOKEN` | name of the env var holding the token |

## `vision` — LOCAL

| Key | Default | |
|---|---|---|
| `enabled` | true | |
| `store_screenshots` | false | keep captured screenshots under `data/cache` |
| `ocr_engine` | `none` | or `tesseract` |

## `meeting` — LOCAL

| Key | Default | |
|---|---|---|
| `diarization` | `energy` | `none`, `energy`, `pyannote` |
| `segment_seconds` | 15 | recording chunk length |
| `known_speakers` | `{}` | e.g. `{"Speaker 1": "Reddy"}` |

## `personality`

| Key | Default | |
|---|---|---|
| `name` | Nova | |
| `user_name` | `""` | used in greetings and memory |
| `style` | intelligent, calm, concise, confident, friendly, slightly witty | injected into the system prompt |
| `max_spoken_sentences` | 3 | voice answers are trimmed to this |

## `ui`

`theme` (`dark` | `light`), `show_timeline` (true).

## `logging`

| Key | Default | |
|---|---|---|
| `level` | INFO | |
| `json_logs` | true | JSON lines under `data/logs/` |
| `store_audio` | false | keep raw microphone recordings (off for privacy) |
| `console` | true | |

## Secrets

Secrets are never part of `config.yaml`. They are read from the environment (or `.env`) on
demand by the tool that needs them and redacted from logs:

```
GITHUB_TOKEN
NOVA_EMAIL_HOST / NOVA_EMAIL_USER / NOVA_EMAIL_PASSWORD / NOVA_SMTP_HOST
```

`.env.example` lists them; `.env` is git-ignored.
