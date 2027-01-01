"""Spoken-language codes for speech-to-text and the planner (no HTTP clients:
the brain reads these at start, before the speech clients load)."""

from __future__ import annotations

import re

# Codes for the languages the docs and the app offer. Any ISO 639-1 code works.
LANGUAGES = {
    "en": "English",
    "es": "Spanish",
    "ca": "Catalan",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "ar": "Arabic",
    "hi": "Hindi",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "ru": "Russian",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "tr": "Turkish",
    "uk": "Ukrainian",
}
# Regions worth naming: they do not change the recognizer's code (Whisper
# takes the base code) but they tell the user and the planner which Spanish
# or Catalan they are speaking.
REGIONS = {
    "es-es": "Spanish (Spain)",
    "es-mx": "Spanish (Mexico)",
    "es-ar": "Spanish (Argentina)",
    "es-co": "Spanish (Colombia)",
    "es-419": "Latin American Spanish",
    "ca-es": "Catalan (Spain)",
    "ca-es-valencia": "Catalan (Valencia)",
    "pt-br": "Portuguese (Brazil)",
    "pt-pt": "Portuguese (Portugal)",
}
# Castilian Spanish from Spain, including speakers with a Catalan accent.
# The recognizer is told not to drift into Catalan, English or a summary, and
# not to cut a long sentence at a natural pause.
_SPANISH_HINT = (
    "The speaker uses Castilian Spanish from Spain and may have a Catalan accent. "
    "Transcribe faithfully in Spanish; do not translate into Catalan or English, "
    "do not summarize, and keep long sentences, natural pauses and fillers."
)
_SPANISH_GENERIC_HINT = (
    "The speaker uses Spanish. Transcribe faithfully in Spanish; do not translate, "
    "do not summarize, and keep long sentences, natural pauses and fillers."
)
_CATALAN_HINT = (
    "The speaker may use Catalan or Castilian Spanish from Spain, sometimes in the same "
    "sentence. Transcribe faithfully in the language actually spoken; do not translate, "
    "do not summarize, and keep long sentences, natural pauses and fillers."
)
_CODE = re.compile(r"^[a-z]{2,3}$")


def normalize_language(code: str | None) -> str:
    """ "es", "ES", "pt-BR", "pt_BR" -> "es", "es", "pt", "pt". "" or "auto" -> "".

    Whisper takes the bare ISO 639-1 code; the region only matters to the
    planner, which reads the same language either way."""
    raw = (code or "").strip().lower().replace("_", "-")
    if raw in {"", "auto", "detect"}:
        return ""
    base = raw.split("-", 1)[0]
    if not _CODE.match(base):
        raise ValueError(f"unknown language {code!r}: use an ISO 639-1 code such as es, fr or pt-BR, or auto")
    return base


def language_name(code: str | None) -> str:
    """A human name for a code, keeping a useful region ("es-ES")."""
    raw = (code or "").strip().lower().replace("_", "-")
    if raw in REGIONS:
        return REGIONS[raw]
    base = normalize_language(code)
    return LANGUAGES.get(base, base)


def transcription_hint(code: str | None) -> str:
    """Extra instructions for speech-to-text, in the speaker's language.

    English is left alone: the recognizer's own defaults are already good.
    Spanish and Catalan get a short hint because a Catalan-accented Castilian
    speaker is often transcribed as Catalan (or as broken English) by small
    models, and a long request with natural pauses is often shortened.
    """
    base = normalize_language(code)
    raw = (code or "").strip().lower().replace("_", "-")
    if base == "es":
        # A bare "es" is the project's Castilian default; other regions get a
        # neutral hint so Mexico/Argentina are not told to expect a Catalan accent.
        return _SPANISH_HINT if raw in ("", "es", "es-es") else _SPANISH_GENERIC_HINT
    if base == "ca":
        return _CATALAN_HINT
    return ""
