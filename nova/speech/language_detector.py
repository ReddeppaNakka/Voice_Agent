"""Heuristic, deterministic language detection for English / Hindi / Telugu / Tamil.

Two signals are combined:

1. **Unicode scripts** - Devanagari -> ``hi``, Telugu -> ``te``, Tamil -> ``ta``.
2. **Romanised word lists** - common Hinglish / Tenglish / Tanglish function words
   written in Latin letters (\"kal\", \"hai\", \"repu\", \"undi\", \"enna\", \"irukku\").

Limits: this is a small keyword heuristic, not a statistical model.  Short inputs,
proper nouns and words shared between languages (\"ki\", \"na\") can be misclassified;
other Indian languages are reported as ``en`` unless their script is present.  Any
mixture with English words marks the result ``is_code_mixed``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_SCRIPT_RANGES: dict[str, tuple[int, int]] = {
    "devanagari": (0x0900, 0x097F),
    "telugu": (0x0C00, 0x0C7F),
    "tamil": (0x0B80, 0x0BFF),
    "latin": (0x0041, 0x024F),
}
_SCRIPT_TO_CODE = {"devanagari": "hi", "telugu": "te", "tamil": "ta", "latin": "en"}
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi", "te": "Telugu", "ta": "Tamil"}

_ROMAN_WORDS: dict[str, set[str]] = {
    "hi": {
        "kal", "hai", "hain", "karna", "karo", "kya", "kaise", "kaisa", "mujhe", "mera", "meri", "tum",
        "aap", "nahi", "nahin", "haan", "bhi", "aur", "kab", "kahan", "kyun", "kyon", "batao", "bata",
        "chahiye", "tha", "thi", "the", "hoga", "hogi", "raha", "rahi", "rahe", "abhi", "yaar", "acha",
        "accha", "theek", "thik", "matlab", "bahut", "bohot", "sab", "kuch", "kuchh", "lekin", "agar",
        "jaldi", "samay", "din", "raat", "subah", "shaam", "yeh", "yah", "woh", "vo", "iska", "uska", "krna",
    },
    "te": {
        "repu", "undi", "cheyali", "avvali", "nenu", "naaku", "nuvvu", "meeru", "ledu", "ledhu", "kavali",
        "unnadi", "unnaru", "unnanu", "cheppu", "cheppandi", "chesthunna", "chesthunnanu", "ela", "enti",
        "emiti", "ekkada", "eppudu", "enduku", "ivvu", "ivvandi", "avunu", "kaadu", "kadu", "chala",
        "manchidi", "bagundi", "ipudu", "ippudu", "tarvata", "roju", "ninna", "kuda", "koncham", "pettu",
        "matladu", "vellali", "randi", "raa", "telusu", "teliyadu", "chudu", "chudandi", "manam", "vaallu",
        "adi", "idi", "ante", "andi", "ani", "nannu", "meeku", "naa", "mee", "mana", "gurinchi", "kosam",
    },
    "ta": {
        "enna", "irukku", "irukkum", "irukken", "naan", "nee", "neenga", "enakku", "unakku", "ungaluku",
        "illa", "illai", "vendum", "venum", "venam", "seyya", "pannu", "pannunga", "panna", "sollu",
        "sollunga", "eppadi", "enga", "eppo", "yen", "yaar", "aama", "seri", "romba", "nalla", "innaiku",
        "naalaiku", "nethu", "ippo", "appuram", "vaanga", "ponga", "theriyum", "theriyala", "paaru",
        "paarunga", "naanga", "avanga", "idhu", "adhu", "ithu", "athu", "nu", "kooda", "konjam", "podu",
    },
}
# Shared, ambiguous romanised tokens that only count when another marker is present.
_WEAK_WORDS: dict[str, set[str]] = {
    "hi": {"ki", "ko", "ka", "se", "me", "na", "to", "ho", "hi"},
    "te": {"ki", "lo", "ni", "nu", "e", "o", "ga"},
    "ta": {"da", "di", "la", "ku"},
}
# Common English words: if the *only* Latin words are these, the text is not code-mixed.
_ENGLISH_HINTS = {
    "the", "a", "an", "is", "are", "was", "were", "what", "when", "where", "who", "how", "why", "please",
    "time", "today", "tomorrow", "meeting", "call", "set", "remind", "reminder", "open", "play", "stop",
    "and", "or", "of", "to", "in", "on", "for", "with", "my", "your", "i", "you", "it", "this", "that",
    "can", "could", "will", "would", "do", "does", "did", "have", "has", "not", "no", "yes", "ok", "okay",
    "hello", "hi", "hey", "nova", "thanks", "thank", "weather", "news", "email", "file", "note", "task",
}

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


@dataclass
class LanguageInfo:
    code: str = "en"
    name: str = "English"
    is_code_mixed: bool = False
    scripts: list[str] = field(default_factory=list)
    mixed_with: str | None = None
    confidence: float = 0.0

    @property
    def label(self) -> str:
        """Human label like \"Telugu (mixed with English)\"."""
        if self.is_code_mixed and self.mixed_with:
            return f"{self.name} (mixed with {LANGUAGE_NAMES.get(self.mixed_with, self.mixed_with)})"
        return self.name


def _script_of(ch: str) -> str | None:
    cp = ord(ch)
    for name, (lo, hi) in _SCRIPT_RANGES.items():
        if lo <= cp <= hi:
            return name
    return None


def detect_language(text: str) -> LanguageInfo:
    """Classify ``text`` as en/hi/te/ta and flag code-mixing. Deterministic; see module notes."""
    if not text or not text.strip():
        return LanguageInfo()

    script_counts: dict[str, int] = {}
    for ch in text:
        if ch.isalpha():
            s = _script_of(ch)
            if s:
                script_counts[s] = script_counts.get(s, 0) + 1
    scripts = sorted(script_counts, key=lambda s: -script_counts[s])

    words = [w.lower() for w in _WORD_RE.findall(text)]
    latin_words = [w for w in words if w.isascii()]
    roman_scores: dict[str, float] = {}
    for code, strong in _ROMAN_WORDS.items():
        strong_hits = sum(1 for w in latin_words if w in strong)
        weak_hits = sum(1 for w in latin_words if w in _WEAK_WORDS.get(code, set()))
        score = strong_hits + (0.5 * weak_hits if strong_hits else 0.0)
        if score:
            roman_scores[code] = score
    english_hits = sum(1 for w in latin_words if w in _ENGLISH_HINTS)

    # 1. Indian script present -> that language dominates.
    indic = [s for s in scripts if s != "latin"]
    if indic:
        code = _SCRIPT_TO_CODE[indic[0]]
        other_latin = [w for w in latin_words if w not in _ROMAN_WORDS.get(code, set()) and w not in _WEAK_WORDS.get(code, set())]
        mixed = bool(other_latin)
        info = LanguageInfo(code, LANGUAGE_NAMES[code], mixed, scripts, "en" if mixed else None)
        info.confidence = 0.95 if not mixed else 0.85
        return info

    # 2. Latin only: romanised Indian language vs English.
    if roman_scores:
        code = max(roman_scores, key=lambda c: (roman_scores[c], c))
        score = roman_scores[code]
        markers = _ROMAN_WORDS[code] | _WEAK_WORDS.get(code, set())
        other = [w for w in latin_words if w not in markers]
        english_like = english_hits > 0 or len(other) >= 2
        total = max(1, len(latin_words))
        info = LanguageInfo(code, LANGUAGE_NAMES[code], english_like, scripts, "en" if english_like else None)
        info.confidence = round(min(1.0, 0.4 + score / total), 2)
        return info

    return LanguageInfo("en", "English", False, scripts, None, 0.9 if latin_words else 0.5)
