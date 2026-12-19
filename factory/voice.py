"""Narration with the free Kokoro voice (Apache-2.0, runs on GitHub's CPU). Speed changes with each scene's mood.

Writes voice.wav for the whole video and words.json (every word with start/end seconds, for captions and sync).
"""
import json
import re

import numpy as np

from . import moods
from .common import log, run, setting

SR = 24000
_pipe = {}


def _pipeline(voice):
    from kokoro import KPipeline
    lang = "b" if voice.startswith("b") else "a"
    if lang not in _pipe:
        _pipe[lang] = KPipeline(lang_code=lang)
    return _pipe[lang]


def _speak(text, voice, speed):
    """Returns (audio float32 array, [(word, start, end)]) for one piece of text."""
    text = text.replace("~", "...")
    parts, words, t = [], [], 0.0
    for res in _pipeline(voice)(text, voice=voice, speed=speed):
        audio = res.audio if hasattr(res, "audio") else res[2]
        a = np.asarray(audio.cpu().numpy() if hasattr(audio, "cpu") else audio, dtype=np.float32)
        toks = [tk for tk in (getattr(res, "tokens", None) or [])
                if getattr(tk, "start_ts", None) is not None and tk.text.strip()]
        if toks:
            for tk in toks:
                words.append([tk.text, t + tk.start_ts, t + (tk.end_ts or tk.start_ts + 0.2)])
        else:  # spread words evenly by length if the model gave no timings
            ws = (getattr(res, "graphemes", None) or text).split()
            dur, tot, pos = len(a) / SR, sum(len(w) + 2 for w in ws) or 1, t
            for w in ws:
                d = dur * (len(w) + 2) / tot
                words.append([w, pos, pos + d])
                pos += d
        parts.append(a)
        t += len(a) / SR
    return (np.concatenate(parts) if parts else np.zeros(1, np.float32)), words


def _clean(words):
    out = []
    for w, s, e in words:
        if out and re.fullmatch(r"[.,!?;:'\")\-…]+", w):
            out[-1][0] += w
            out[-1][2] = e
        else:
            out.append([w, s, e])
    return out


def narrate(scenes, out_dir, voice=None, scene_gap=0.45):
    """scenes: [{n, text, mood}] -> writes voice.wav + words.json; returns timeline dict."""
    import soundfile as sf
    voice = voice or setting("VOICE", "am_michael")
    pieces, words, scene_times, t = [], [], [], 0.0
    for s in scenes:
        audio, ws = _speak(s["text"], voice, moods.speed(s.get("mood")))
        start = t
        for w, a, b in _clean(ws):
            words.append({"w": w, "s": round(start + a, 3), "e": round(start + b, 3), "scene": s["n"]})
        gap = np.zeros(int(SR * scene_gap), np.float32)
        pieces += [audio, gap]
        t += len(audio) / SR + scene_gap
        scene_times.append({"n": s["n"], "start": round(start, 3), "end": round(start + len(audio) / SR, 3),
                            "mood": s.get("mood")})
        log(f"voice scene {s['n']}: {len(audio) / SR:.1f}s")
    raw = out_dir / "voice_raw.wav"
    sf.write(raw, np.concatenate(pieces), SR)
    pitch = float(setting("VOICE_PITCH", "0.95"))
    deepen = f"asetrate={SR}*{pitch},aresample={SR},atempo={1 / pitch:.5f}," if pitch != 1.0 else ""
    run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af", deepen + "bass=g=2:f=120,loudnorm=I=-16:TP=-1.5",
         "-ar", "48000", "-ac", "1", out_dir / "voice.wav"])
    raw.unlink()
    total_words = sum(len(s["text"].split()) for s in scenes)
    wpm = total_words / (t / 60)
    timeline = {"duration": round(t, 2), "wpm": round(wpm, 1), "scenes": scene_times, "voice": voice}
    (out_dir / "words.json").write_text(json.dumps(words))
    (out_dir / "timeline.json").write_text(json.dumps(timeline, indent=1))
    log(f"narration {t / 60:.1f} min at {wpm:.0f} words/min (target {setting('TARGET_WPM', '155')})")
    return timeline, words


def audition(lines, out_dir, voices=("am_michael", "bm_george", "am_onyx")):
    """SOP G step 4: the same lines read by 3 voices at the same loudness."""
    import soundfile as sf
    files = []
    for v in voices:
        try:
            a, _ = _speak(" ".join(lines), v, 1.05)
        except Exception as e:
            log("voice failed", v, e)
            continue
        raw = out_dir / f"aud_{v}.wav"
        sf.write(raw, a, SR)
        out = out_dir / f"voice-audition-{v}.mp3"
        run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af", "loudnorm=I=-16:TP=-1.5", out])
        raw.unlink()
        files.append(out)
    return files
