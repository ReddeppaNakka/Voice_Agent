"""Choose a TTS engine from configuration with graceful local-only fallback."""
from __future__ import annotations

import sys
from typing import Callable

from nova.app.config import NovaConfig
from nova.logging.diagnostics import Diagnostics
from nova.logging.logger import get_logger
from nova.tts.engine import NullTTS, TTSEngine
from nova.tts.mock import MockTTS

log = get_logger(__name__)

LOCAL_FALLBACK_ORDER = ("piper", "pyttsx3", "sapi")


def _builders(config: NovaConfig) -> dict[str, Callable[[], TTSEngine]]:
    def piper() -> TTSEngine:
        from nova.tts.piper import PiperTTS

        return PiperTTS(config.tts)

    def pyttsx3() -> TTSEngine:
        from nova.tts.pyttsx3_engine import Pyttsx3TTS

        return Pyttsx3TTS(config.tts)

    def sapi() -> TTSEngine:
        from nova.tts.sapi import SapiTTS

        return SapiTTS(config.tts)

    def gtts() -> TTSEngine:
        from nova.tts.gtts_engine import GTTSEngine

        lang = config.whisper.language if config.whisper.language != "auto" else "en"
        return GTTSEngine(lang=lang)

    return {"piper": piper, "pyttsx3": pyttsx3, "sapi": sapi, "gtts": gtts, "mock": MockTTS, "none": NullTTS}


def create_tts(config: NovaConfig, diagnostics: Diagnostics) -> TTSEngine:
    """Build ``config.tts.engine``; on failure fall back piper -> pyttsx3 -> sapi -> mock.

    gTTS (online) is only ever used when explicitly configured.  Health \"TTS\" records
    the engine actually chosen.
    """
    wanted = config.tts.engine
    builders = _builders(config)
    if wanted == "none":
        diagnostics.set_health("TTS", "disabled", "voice output off")
        return NullTTS()

    order: list[str] = [wanted]
    for name in LOCAL_FALLBACK_ORDER:
        if name not in order:
            order.append(name)
    errors: list[str] = []
    for name in order:
        if name == "sapi" and sys.platform != "win32":
            continue
        try:
            engine = builders[name]()
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e}")
            log.info("TTS engine %s unavailable: %s", name, e)
            continue
        detail = engine.name if name == wanted else f"{engine.name} (fallback from {wanted})"
        if name != wanted:
            log.warning("TTS engine '%s' unavailable; using %s", wanted, engine.name)
        diagnostics.set_health("TTS", "ready", detail, local=engine.local)
        return engine

    log.warning("no local TTS engine available; voice output is mocked. %s", "; ".join(errors))
    diagnostics.set_health("TTS", "unavailable", "no engine available - responses shown as text only")
    return MockTTS()
