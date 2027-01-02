#!/usr/bin/env python3
"""Transcribe a real WAV with the configured speech-to-text backend.

This is the reproducible half of real-voice validation. It does not need a
microphone and never synthesizes a transcript: it sends the WAV's actual PCM
to the chosen STT. The Windows app's --voicetest covers its on-device
System.Speech engine; a real microphone test still needs a Windows session
with an audio input device.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import wave
from pathlib import Path

from freefall.audio.stt import MissingSTTKey, make_stt
from freefall.config import Config


def read_pcm(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
            raise SystemExit(
                "expected mono 16-bit PCM WAV; convert with: "
                f"ffmpeg -i {path} -ar 16000 -ac 1 -sample_fmt s16 /tmp/speech-16k.wav"
            )
        return audio.readframes(audio.getnframes()), audio.getframerate()


async def run(stt_spec: str, wav: Path, language: str, expected: str) -> int:
    pcm, rate = read_pcm(wav)
    config = Config(stt_language=language)
    try:
        stt = make_stt(stt_spec, config)
        started = time.perf_counter()
        text = await stt.transcribe(pcm, rate)
        elapsed = time.perf_counter() - started
    except MissingSTTKey as exc:
        print(json.dumps({"status": "SKIP", "reason": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        print(json.dumps({"status": "FAIL", "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    ok = bool(text.strip()) and (not expected or expected.lower() in text.lower())
    print(
        json.dumps(
            {
                "status": "PASS" if ok else "FAIL",
                "stt": stt_spec,
                "wav": str(wav),
                "rate": rate,
                "seconds": round(len(pcm) / 2 / rate, 2),
                "elapsed_s": round(elapsed, 2),
                "expected": expected,
                "transcript": text,
            },
            ensure_ascii=False,
        )
    )
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wav", type=Path, required=True, help="mono 16-bit PCM WAV")
    parser.add_argument("--stt", default="whisper-local", help="STT spec, e.g. whisper-local or fake:hola")
    parser.add_argument("--language", default="", help="ISO 639-1 hint, e.g. es or es-ES")
    parser.add_argument("--expected", default="", help="substring that must appear in the transcript")
    args = parser.parse_args()
    return asyncio.run(run(args.stt, args.wav, args.language, args.expected))


if __name__ == "__main__":
    raise SystemExit(main())
