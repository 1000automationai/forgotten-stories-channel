"""Voice comparison (owner, 23 Dec 2026): the same passage read 4 ways, so the owner can choose by ear.
A = Kokoro, old flat delivery   B = Kokoro, new human-like delivery
C = Gemini TTS "Charon" with a style direction per scene   D = Gemini TTS "Orus" with the same directions
Usage: python -m factory.voice_compare <video folder> <scene numbers, e.g. 3,4,9>
"""
import base64, json, os, sys, time
from pathlib import Path

import numpy as np
import requests

from . import voice
from .common import log, run, setting

STYLE = {"danger": "tense and hushed, building suspense, as if something is at the door",
         "tense": "low and urgent, holding your breath, careful pauses",
         "authority": "firm, steady and quietly powerful, every word deliberate",
         "warm joy": "warm, gentle and moved, a little smile in the voice",
         "misery": "soft, heavy and sad, slow", "wonder": "quiet awe, slow and open",
         "curious": "intrigued, leaning in, conversational", "bittersweet": "tender and reflective",
         "grief": "very soft and slow, grieving", "eerie": "low, slow and uneasy", "naive hope": "light and hopeful"}


def gemini_tts(text, style, voice_name, key):
    r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200", timeout=60)
    models = [m["name"].split("/")[-1] for m in r.json().get("models", []) if "tts" in m["name"].lower()]
    models.sort(key=lambda m: ("pro" in m, "preview" in m))   # prefer flash, stable
    log("TTS models:", models)
    for model in models:
        body = {"contents": [{"parts": [{"text": f"You are narrating a history documentary. Read this {style}. "
                                                  f"Sound like a real human narrator, natural and expressive:\n\n{text}"}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}}}}
        for attempt in range(3):
            res = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}",
                                json=body, timeout=300)
            if res.ok:
                part = res.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                return np.frombuffer(base64.b64decode(part["data"]), dtype="<i2").astype(np.float32) / 32768, model
            log("gemini tts", model, res.status_code, res.text[:200])
            if res.status_code in (429, 503):
                time.sleep(30 * (attempt + 1))
            else:
                break
    raise RuntimeError("no Gemini TTS model worked")


def main(folder, nums):
    import soundfile as sf
    folder = Path(folder)
    script = json.loads((folder / "script.json").read_text())
    scenes = [s for s in script["scenes"] if s["n"] in nums]
    out = Path("voice-compare"); out.mkdir(exist_ok=True)
    for name, human in (() if os.environ.get("PIPELINE_ONLY") else (("A-kokoro-flat", "0"), ("B-kokoro-human", "1"))):
        os.environ["VOICE_HUMAN"] = human
        voice.narrate(scenes, out)
        run(["ffmpeg", "-v", "error", "-y", "-i", out / "voice.wav", "-b:a", "160k", out / f"{name}.mp3"])
    if os.environ.get("PIPELINE_ONLY"):
        os.environ["VOICE_ENGINE"] = "gemini"
        tl, words = voice.narrate(scenes, out)
        log("PIPELINE engine:", tl.get("engine"), "words heard (worst scene):", tl.get("words_heard"),
            "wpm:", tl.get("wpm"))
        log("first words:", words[:12])
        run(["ffmpeg", "-v", "error", "-y", "-i", out / "voice.wav", "-b:a", "160k", out / "E-factory-orus.mp3"])
        for f in ("voice.wav", "words.json", "timeline.json"):
            (out / f).unlink(missing_ok=True)
        return
    key = os.environ["GEMINI_API_KEY"]
    for name, vname in (("C-gemini-charon", "Charon"), ("D-gemini-orus", "Orus")):
        try:
            pieces = []
            for s in scenes:
                a, model = gemini_tts(s["text"].replace("~", "..."), STYLE.get(s.get("mood"), "natural"), vname, key)
                pieces += [a, np.zeros(int(24000 * 0.45), np.float32)]
            sf.write(out / "g.wav", np.concatenate(pieces), 24000)
            run(["ffmpeg", "-v", "error", "-y", "-i", out / "g.wav", "-af", "loudnorm=I=-16:TP=-1.5",
                 "-b:a", "160k", out / f"{name}.mp3"])
            log(name, "made with", model)
        except Exception as e:
            log(name, "failed:", e)
    for f in ("voice.wav", "g.wav", "words.json", "timeline.json"):
        (out / f).unlink(missing_ok=True)


if __name__ == "__main__":
    main(sys.argv[1], [int(x) for x in sys.argv[2].split(",")])
