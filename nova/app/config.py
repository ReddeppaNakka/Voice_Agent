"""Centralised configuration for NOVA.

Resolution order (later overrides earlier):

1. Built-in defaults (the pydantic models below)
2. ``config.yaml`` (or the file passed to :func:`load_config`)
3. ``.env`` file in the project root
4. Environment variables ``NOVA_<SECTION>__<FIELD>`` (e.g. ``NOVA_LLM__MODEL=llama3``)
5. Explicit overrides passed programmatically (CLI flags)

Every subsystem is tagged ``LOCAL`` or ``OPTIONAL ONLINE`` in its docstring.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
ENV_PREFIX = "NOVA_"


class PathsConfig(BaseModel):
    """LOCAL — where NOVA keeps its private data."""

    data_dir: Path = PROJECT_ROOT / "data"
    transcripts_dir: Path = PROJECT_ROOT / "transcripts"
    plugins_dir: Path = PROJECT_ROOT / "plugins"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nova.db"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def meetings_dir(self) -> Path:
        return self.data_dir / "meetings"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def embeddings_dir(self) -> Path:
        return self.data_dir / "embeddings"

    @property
    def memories_dir(self) -> Path:
        return self.data_dir / "memories"

    def ensure(self) -> None:
        for p in (
            self.data_dir, self.transcripts_dir, self.plugins_dir, self.logs_dir,
            self.documents_dir, self.meetings_dir, self.cache_dir, self.embeddings_dir,
            self.memories_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)


class AudioConfig(BaseModel):
    """LOCAL — microphone/speaker settings."""

    sample_rate: int = 16000
    channels: int = 1
    chunk_ms: int = 30
    input_device: int | str | None = None
    output_device: int | str | None = None
    backend: Literal["sounddevice", "mock"] = "sounddevice"


class VADConfig(BaseModel):
    """LOCAL — voice activity detection."""

    enabled: bool = True
    engine: Literal["energy", "webrtc"] = "energy"
    threshold: float = 0.01
    silence_timeout: float = 1.2
    max_recording_seconds: float = 30.0
    min_speech_duration: float = 0.3
    pre_roll_ms: int = 300


class WakeWordConfig(BaseModel):
    """LOCAL — wake-word activation."""

    enabled: bool = False
    words: list[str] = Field(default_factory=lambda: ["hey nova", "nova"])
    engine: Literal["whisper", "openwakeword", "mock"] = "whisper"
    passive_mode: bool = True
    active_timeout_seconds: float = 20.0


class WhisperConfig(BaseModel):
    """LOCAL — speech recognition."""

    engine: Literal["openai", "faster", "mock"] = "openai"
    model: Literal["tiny", "base", "small", "medium", "large", "large-v3"] = "base"
    language: str = "auto"  # ISO code or "auto"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    compute_type: str = "int8"  # faster-whisper only
    temperature: float = 0.0
    beam_size: int = 5
    initial_prompt: str | None = None


class TTSConfig(BaseModel):
    """LOCAL — text to speech. gTTS (online) is intentionally not the default."""

    engine: Literal["piper", "pyttsx3", "sapi", "gtts", "mock", "none"] = "piper"
    voice: str = "en_US-lessac-medium"
    piper_model_dir: Path | None = None
    speed: float = 1.0
    sentence_streaming: bool = True


class LLMConfig(BaseModel):
    """LOCAL — Ollama by default."""

    provider: Literal["ollama", "mock"] = "ollama"
    model: str = "mistral"
    vision_model: str = "llava"
    embedding_model: str = "nomic-embed-text"
    host: str = "http://localhost:11434"
    timeout_seconds: float = 120.0
    retries: int = 2
    temperature: float = 0.4
    num_ctx: int = 4096
    max_history_messages: int = 20
    context_token_budget: int = 3000
    keep_alive: str = "10m"


class MemoryConfig(BaseModel):
    """LOCAL — short and long-term memory."""

    enabled: bool = True
    embedding_provider: Literal["hash", "ollama", "sentence-transformers"] = "hash"
    embedding_dimensions: int = 256
    max_short_term_messages: int = 30
    retrieval_top_k: int = 5
    min_similarity: float = 0.25


class RAGConfig(BaseModel):
    """LOCAL — document retrieval."""

    enabled: bool = True
    chunk_size: int = 800
    chunk_overlap: int = 120
    top_k: int = 4
    min_score: float = 0.15
    extra_document_dirs: list[Path] = Field(default_factory=list)


class SecurityConfig(BaseModel):
    """LOCAL — permissions and sandboxing."""

    confirm_from_risk: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"] = "HIGH"
    allowed_paths: list[Path] = Field(default_factory=lambda: [Path.home()])
    denied_paths: list[Path] = Field(
        default_factory=lambda: [Path.home() / ".ssh", Path.home() / ".gnupg", Path.home() / ".aws"]
    )
    shell_allowlist: list[str] = Field(
        default_factory=lambda: [
            "git", "python", "pip", "pytest", "ls", "dir", "cat", "type", "echo",
            "node", "npm", "ollama", "where", "which", "pwd",
        ]
    )
    disabled_tools: list[str] = Field(default_factory=list)
    max_shell_timeout: float = 60.0


class OnlineConfig(BaseModel):
    """OPTIONAL ONLINE — internet-dependent capabilities. Off by default."""

    enabled: bool = False
    check_url: str = "https://www.google.com/generate_204"
    weather_provider: Literal["open-meteo", "mock"] = "open-meteo"
    default_location: str = ""
    search_provider: Literal["duckduckgo", "mock"] = "duckduckgo"
    news_feeds: list[str] = Field(
        default_factory=lambda: ["https://hnrss.org/frontpage", "https://feeds.bbci.co.uk/news/technology/rss.xml"]
    )
    github_token_env: str = "GITHUB_TOKEN"


class VisionConfig(BaseModel):
    """LOCAL — screenshots and vision-language models via Ollama."""

    enabled: bool = True
    store_screenshots: bool = False
    ocr_engine: Literal["tesseract", "none"] = "none"


class MeetingConfig(BaseModel):
    """LOCAL — meeting intelligence."""

    diarization: Literal["none", "energy", "pyannote"] = "energy"
    segment_seconds: float = 15.0
    known_speakers: dict[str, str] = Field(default_factory=dict)  # "Speaker 1" -> "Reddy"


class PersonalityConfig(BaseModel):
    name: str = "Nova"
    user_name: str = ""
    style: str = "intelligent, calm, concise, confident, friendly, slightly witty"
    max_spoken_sentences: int = 3


class UIConfig(BaseModel):
    theme: Literal["dark", "light"] = "dark"
    show_timeline: bool = True


class LoggingConfig(BaseModel):
    level: str = "INFO"
    json_logs: bool = True
    store_audio: bool = False
    console: bool = True


class NovaConfig(BaseModel):
    paths: PathsConfig = Field(default_factory=PathsConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    vad: VADConfig = Field(default_factory=VADConfig)
    wake_word: WakeWordConfig = Field(default_factory=WakeWordConfig)
    whisper: WhisperConfig = Field(default_factory=WhisperConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    rag: RAGConfig = Field(default_factory=RAGConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    online: OnlineConfig = Field(default_factory=OnlineConfig)
    vision: VisionConfig = Field(default_factory=VisionConfig)
    meeting: MeetingConfig = Field(default_factory=MeetingConfig)
    personality: PersonalityConfig = Field(default_factory=PersonalityConfig)
    ui: UIConfig = Field(default_factory=UIConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    mode: str = "general"

    @field_validator("mode")
    @classmethod
    def _lower_mode(cls, v: str) -> str:
        return v.lower()

    @classmethod
    def mock(cls, **overrides: Any) -> "NovaConfig":
        """A configuration that needs no hardware, models or network (for tests)."""
        base: dict[str, Any] = {
            "audio": {"backend": "mock"},
            "whisper": {"engine": "mock"},
            "tts": {"engine": "mock"},
            "llm": {"provider": "mock"},
            "wake_word": {"engine": "mock"},
            "online": {"weather_provider": "mock", "search_provider": "mock"},
        }
        return cls(**_deep_merge(base, overrides))


# --------------------------------------------------------------------------- loading
def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _coerce(value: str) -> Any:
    low = value.strip().lower()
    if low in {"true", "yes", "on"}:
        return True
    if low in {"false", "no", "off"}:
        return False
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if "," in value:
        return [v.strip() for v in value.split(",") if v.strip()]
    return value


def _env_overrides(environ: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, raw in environ.items():
        if not key.startswith(ENV_PREFIX):
            continue
        path = key[len(ENV_PREFIX):].lower().split("__")
        if len(path) < 2:
            if len(path) == 1 and path[0] == "mode":
                out["mode"] = raw
            continue
        node = out
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = _coerce(raw)
    return out


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    import yaml

    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping at the top level")
    return data


def load_config(
    config_file: Path | str | None = None,
    overrides: dict[str, Any] | None = None,
    env_file: Path | str | None = None,
    use_environ: bool = True,
) -> NovaConfig:
    """Build the effective configuration. See module docstring for precedence."""
    data: dict[str, Any] = {}
    yaml_path = Path(config_file) if config_file else PROJECT_ROOT / "config.yaml"
    data = _deep_merge(data, _load_yaml(yaml_path))

    if use_environ:
        file_env: dict[str, str] = {}
        env_path = Path(env_file) if env_file else PROJECT_ROOT / ".env"
        if env_path.exists():
            try:
                from dotenv import dotenv_values

                file_env = {k: v for k, v in dotenv_values(env_path).items() if v is not None}
            except ImportError:  # pragma: no cover
                file_env = {}
        merged_env = {**file_env, **os.environ}
        data = _deep_merge(data, _env_overrides(merged_env))

    if overrides:
        data = _deep_merge(data, overrides)
    return NovaConfig(**data)


def dump_example_yaml() -> str:
    """Return a YAML template of every setting (used by ``nova --config``)."""
    import yaml

    raw = NovaConfig().model_dump(mode="json")
    return yaml.safe_dump(raw, sort_keys=False, default_flow_style=False)
