"""Spanish from Spain, Catalan-accented Castilian and long natural pauses.

These tests use synthesized audio and scripted clients: no microphone, no
network and no speech model is needed.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from freefall import cli
from freefall.audio import EnergyVAD, VoicePipeline
from freefall.audio import voice as voice_module
from freefall.audio.languages import language_name, normalize_language, transcription_hint
from freefall.audio.stt import make_stt
from freefall.audio.utterance import is_stop
from freefall.config import Config
from freefall.decide.local import LocalDecider, imperative
from freefall.decide import base as dq

RATE = 16_000
VOICED = b"\x00\x20" * 1600  # 100 ms of speech-level PCM16


def tone(seconds: float) -> bytes:
    return b"\x00\x20" * int(RATE * seconds)


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(RATE * seconds)


def boundaries(vad: EnergyVAD, pcm: bytes, chunk_ms: int = 30) -> list[tuple[str, float]]:
    step = RATE * chunk_ms // 1000 * 2
    out = []
    for i in range(0, len(pcm), step):
        out += [(e.kind, e.t) for e in vad.feed(pcm[i : i + step]) if e.kind != "speech"]
    return out


def test_catalan_and_spain_spanish_have_names_and_a_transcription_hint():
    assert normalize_language("ca-ES") == "ca"
    assert language_name("ca") == "Catalan"
    assert language_name("ca-ES") == "Catalan (Spain)"
    assert language_name("es-ES") == "Spanish (Spain)"
    es = transcription_hint("es-ES")
    assert "Castilian Spanish from Spain" in es
    assert "Catalan accent" in es
    assert "do not translate" in es and "natural pauses" in es
    assert "Catalan" in transcription_hint("ca")
    assert "Catalan accent" not in transcription_hint("es-MX")


def test_cli_keeps_the_region_for_the_hint_but_sends_the_base_code():
    args = cli.build_parser().parse_args(["run", "--stt-language", "es-ES", "--no-tap"])
    cfg = cli._config_from_args(args)
    assert cfg.stt_language == "es-es"
    stt = make_stt("openai:gpt-4o-mini-transcribe", cfg)
    assert stt.form()["language"] == "es"
    assert "Castilian Spanish from Spain" in stt.form()["prompt"]


def test_spanish_and_catalan_stt_prompts_are_sent_to_openai_compatible_servers():
    stt = make_stt("openai:gpt-4o-mini-transcribe", Config(stt_language="es-ES"))
    form = stt.form()
    assert form["language"] == "es"
    assert "Castilian Spanish from Spain" in form["prompt"]
    assert "natural pauses" in form["prompt"]

    gemini = make_stt("gemini:gemini-3.5-flash-lite", Config(stt_language="ca-ES"))
    assert gemini.prompt.startswith("The speaker uses Catalan (Spain).")
    assert "long sentences" in gemini.prompt

    mexican = make_stt("gemini:gemini-3.5-flash-lite", Config(stt_language="es-MX"))
    assert "Spanish (Mexico)" in mexican.prompt
    assert "Catalan accent" not in mexican.prompt


def test_spanish_and_catalan_requests_are_addressed_to_the_agent():
    for text in (
        "Vale, abre el explorador y busca vuelos a Palma para el viernes",
        "Oye, ¿puedes mirar cuánto espacio queda en el disco?",
        "Obre el navegador, si us plau, i busca el correu de la feina",
        "Fes una llista del que ocupa més espai i després allibera'l",
    ):
        assert imperative(text), text
        assert asyncio.run(LocalDecider().decide([dq.addressed_to_agent()], text=text))[0].probability > 0.5
    assert not imperative("I've a feeling it will rain")


def test_catalan_and_spanish_stop_words_are_whole_utterances_only():
    for text in ("para", "para ya", "basta ya", "silencio", "atura't", "atura això", "prou", "cancel·la", "deixa-ho"):
        assert is_stop(text), text
    assert not is_stop("para el temporizador")
    assert not is_stop("deixa el document obert")


def test_a_natural_pause_does_not_split_a_long_spanish_phrase():
    pcm = silence(0.2) + tone(0.5) + silence(0.7) + tone(0.6) + silence(1.0)
    events = boundaries(EnergyVAD(rate=RATE, hangover_ms=850), pcm)
    assert [kind for kind, _ in events] == ["start", "end"], events
    assert events[-1][1] > 0.2 + 0.5 + 0.7 + 0.6


def test_a_long_dictation_can_exceed_the_old_twenty_second_cap():
    pcm = silence(0.2) + tone(21.0) + silence(1.0)
    events = boundaries(EnergyVAD(rate=RATE, hangover_ms=500, max_utterance_s=30), pcm)
    assert [kind for kind, _ in events] == ["start", "end"], events
    assert events[-1][1] > 21.0


def test_the_pipeline_uses_the_configured_pause_and_cap(monkeypatch):
    seen = {}

    class CapturingVAD(EnergyVAD):
        def __init__(self, **kwargs):
            seen.update(kwargs)
            super().__init__(**kwargs)

    async def chunks():
        yield VOICED, RATE
        yield silence(1.0), RATE

    monkeypatch.setattr(voice_module, "EnergyVAD", CapturingVAD)
    pipe = VoicePipeline(
        SimpleNamespace(transcribe=lambda pcm, rate: _text("hola")),
        None,
        hangover_ms=850,
        max_utterance_s=30,
        on_final=lambda text: None,
    )
    asyncio.run(pipe.run(chunks()))
    assert seen["hangover_ms"] == 850
    assert seen["max_utterance_s"] == 30


async def _text(value: str) -> str:
    return value
