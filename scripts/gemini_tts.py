#!/usr/bin/env python3
"""Narration with Google Gemini TTS (free tier). The key comes from the GEMINI_API_KEY secret."""
import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
MODEL = os.environ.get("GEMINI_TTS_MODEL") or "gemini-3.8-flash-tts"
CACHE = Path(__file__).resolve().parent.parent / ".cache" / "gemini-tts"
DEFAULT_STYLE = "calm, somber documentary narrator, American English, slightly slow"
RETRY_WAITS = (20, 40, 65, 65)


def _audio_bytes(payload):
    found = [
        item["data"]
        for step in payload.get("steps", []) if step.get("type") == "model_output"
        for item in step.get("content", []) if item.get("type") == "audio" and item.get("data")
    ]
    if not found:
        raise RuntimeError("Google returned no audio for this line.")
    return base64.b64decode(found[-1])


def _request(body, key):
    request = urllib.request.Request(
        URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
    )
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "ignore")[:400]
            retry = error.code == 429 or error.code >= 500
            if not retry or attempt == len(RETRY_WAITS):
                hint = {
                    400: "Check the voice name and the script.",
                    403: "Check the GEMINI_API_KEY secret.",
                    429: "The free quota is used up. Try again later or choose the kokoro engine.",
                }.get(error.code, "")
                raise RuntimeError(f"Google TTS error {error.code}. {hint} {detail}") from None
            print(f"  Google says {error.code}, waiting {RETRY_WAITS[attempt]}s...", flush=True)
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == len(RETRY_WAITS):
                raise RuntimeError(f"Could not reach Google TTS: {error}") from None
        time.sleep(RETRY_WAITS[attempt])


def synthesize(texts, workdir, voice="Charon", style=""):
    """One WAV per scene. Finished lines are cached so a re-run does not spend quota again."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY is empty. Add it in Settings > Secrets and variables > Actions, "
            "or choose the kokoro engine."
        )
    style = style.strip() or DEFAULT_STYLE
    CACHE.mkdir(parents=True, exist_ok=True)
    Path(workdir).mkdir(parents=True, exist_ok=True)
    paths = []
    for index, text in enumerate(texts):
        digest = hashlib.sha256(f"{MODEL}|{voice}|{style}|{text}".encode("utf-8")).hexdigest()[:24]
        cached = CACHE / f"{digest}.wav"
        if not cached.exists():
            print(f"  [Gemini {voice}] scene {index + 1}/{len(texts)}", flush=True)
            data = _audio_bytes(_request({
                "model": MODEL,
                "input": [{"type": "user_input", "content": [{
                    "type": "text",
                    "text": text,
                    "annotations": [{"type": "speech_metadata", "style": style}],
                }]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": voice}]},
            }, key))
            temp = cached.with_suffix(".part")
            if data[:4] == b"RIFF":
                temp.write_bytes(data)
            else:
                with wave.open(str(temp), "wb") as handle:
                    handle.setnchannels(1)
                    handle.setsampwidth(2)
                    handle.setframerate(24000)
                    handle.writeframes(data)
            temp.replace(cached)
        out = Path(workdir) / f"narration_{index:02d}.wav"
        out.write_bytes(cached.read_bytes())
        paths.append(out)
    return paths
