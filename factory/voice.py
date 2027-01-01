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


# ---- human-like delivery (owner, 23 Dec 2026): keep the AI voice but vary tempo, pauses and emphasis
# sentence by sentence, the way a real narrator does, instead of one flat speed per scene.
_TURN = re.compile(r"^(but|yet|then|still|and then|suddenly|until|so|now|instead)\b", re.I)


def _sentences(text):
    text = text.replace("~", " ~ ")
    out = []
    for chunk in re.split(r"(?<=[.!?…])\s+|\s*~\s*", text):
        chunk = chunk.strip()
        if chunk:
            out.append(chunk)
    beats = [m.start() for m in re.finditer("~", text)]
    return out, bool(beats)


def _delivery(sent, base, rng, nxt=""):
    """Speed and the pause after one sentence, like a human narrator."""
    n = len(sent.split())
    f = 1.0
    if sent.endswith("?"):
        f *= 0.95                      # questions: a touch slower, as if wondering
    if n <= 6:
        f *= 0.93                      # short punchy lines land slower
    elif n >= 22:
        f *= 1.04                      # long explaining lines move a little faster
    if re.search(r"\d|hundred|thousand|nineteen|twenty", sent, re.I):
        f *= 0.97                      # dates and numbers: clearer
    if sent.endswith("!"):
        f *= 1.03
    f *= 1 + rng.uniform(-0.03, 0.03)  # natural wobble so no two lines share a tempo
    pause = 0.22 + rng.uniform(0, 0.12)
    if sent.endswith("?"):
        pause += 0.25                  # let a question hang
    if n <= 6:
        pause += 0.15
    if _TURN.match(nxt or ""):
        pause += 0.2                   # breath before a turn ("But...", "Then...")
    return base * f, pause


# ---- Gemini voice (owner's choice 23 Dec 2026: Gemini "Orus", directed by each scene's mood) ----------
GEMINI_STYLE = {"danger": "tense and hushed, building suspense", "tense": "low and urgent, careful pauses",
                "authority": "firm, steady and quietly powerful, every word deliberate",
                "warm joy": "warm, gentle and moved, a little smile in the voice", "misery": "soft, heavy and sad",
                "wonder": "quiet awe, slow and open", "curious": "intrigued, leaning in, conversational",
                "bittersweet": "tender and reflective", "grief": "very soft and slow, grieving",
                "eerie": "low, slow and uneasy", "naive hope": "light and hopeful"}
_tts_models = []


def _gemini_models(key):
    import requests
    if not _tts_models:
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200", timeout=60)
        ms = [m["name"].split("/")[-1] for m in r.json().get("models", []) if "tts" in m["name"].lower()]
        ms.sort(key=lambda m: ("lite" in m, "pro" in m, "preview" in m))
        _tts_models.extend(ms)
        log("Gemini TTS models:", ms)
    return _tts_models


class VoiceQuota(RuntimeError):
    pass


_dead_keys = set()
_last_heard = []
_DIRECTION = {"say", "calmly", "clearly", "steady", "even", "unhurried", "pace", "warm", "engaged", "documentary", "narrator", "like", "real"}


def _gemini_say(text, mood, cache):
    """One scene with the Gemini voice. Cached by text+mood+voice, so a rebuild never spends quota twice."""
    import base64, hashlib, os, time
    import requests
    import soundfile as sf
    vname = setting("GEMINI_VOICE", "Orus")
    style = GEMINI_STYLE.get(mood or "", "natural and engaged")
    if setting("VOICE_STEADY", "1") == "1":  # owner 31 Dec: mood styles made some scenes rush, others drag
        style = "calmly and clearly at one steady, even, unhurried pace, warm and engaged"
    h = hashlib.sha1(f"{vname}|{style}|{text}".encode()).hexdigest()[:16]
    # Owner 31 Dec 2026: "voice has to be of same person through out video". Different Gemini TTS models sound like
    # different people, so ONE model only (no switching on quota errors) and the model is part of the cache name.
    model = setting("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts")
    tag = model.replace("gemini-", "").replace("-", "")
    for f in (cache / f"{h}-{tag}.wav", cache.parent.parent / "voice_cache" / f"{h}-{tag}.flac"):
        if f.exists():
            a, _ = sf.read(f, dtype="float32")
            return a
    f = cache / f"{h}-{tag}.wav"
    # Several free keys (each Google project has its own daily voice limit); same model, so the same voice.
    keys = [os.environ[k] for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GEMINI_API_KEY_3") if os.environ.get(k)]
    # Short "Say <style>:" form: longer instructions get read aloud (seen in the 23 Dec test).
    prompt = f"Say {style}, like a real documentary narrator: {text}"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": vname}}}}}
    last = ""
    global _dead_keys
    for rnd in range(4 * len(keys)):
        live = [k for k in keys if k not in _dead_keys]
        if not live:
            break
        key = live[0]
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                              f"?key={key}", json=body, timeout=300)
        except Exception as e:
            log("gemini voice", model, e); time.sleep(30); continue
        if r.ok:
            data = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
            a = np.frombuffer(base64.b64decode(data), dtype="<i2").astype(np.float32) / 32768
            cache.mkdir(parents=True, exist_ok=True)
            sf.write(f, a, SR)
            return a
        last = f"{r.status_code} {r.text[:160]}"
        log("gemini voice", model, last)
        if r.status_code == 429 and "PerDay" in r.text:
            _dead_keys.add(key)  # this key's daily quota is gone: try the next key (same model)
            log(f"gemini voice: key {keys.index(key) + 1} used up for today")
            continue
        time.sleep(40 * (rnd + 1))
    raise VoiceQuota(f"Gemini voice {model} unavailable ({last[:80]}). Same-voice rule: no other model is used. "
                     "Scenes made so far are saved; run again after the daily reset (13:30 India time).")


_asr = None


def _even_pace(audio, ws, n):
    """Every scene at the same speaking speed (owner 31 Dec 2026: 'in some places very fast, in some normal').
    Measures words per minute of the spoken part and time-stretches the scene to VOICE_TARGET_WPM (before the
    overall VOICE_TEMPO). Pitch is kept (ffmpeg atempo)."""
    import subprocess, tempfile, soundfile as sf
    target = float(setting("VOICE_TARGET_WPM", "150"))
    if not ws or target <= 0:
        return audio, ws
    span = ws[-1][2] - ws[0][1]
    if span < 3:
        return audio, ws
    wpm = 60 * len(ws) / span
    f = max(0.8, min(1.25, wpm / target))  # >1 = too fast -> slow down
    if abs(f - 1) < 0.03:
        return audio, ws
    with tempfile.TemporaryDirectory() as d:
        a, b = f"{d}/a.wav", f"{d}/b.wav"
        sf.write(a, audio, SR)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a, "-af", f"atempo={1 / f:.4f}", b], check=True)
        out, _ = sf.read(b, dtype="float32")
    log(f"voice scene {n}: {wpm:.0f} wpm -> {target:.0f} wpm (x{1 / f:.2f})")
    return out, [[w, x * f, y * f] for w, x, y in ws]



def _direction_end(text):
    """End time of a read-out direction at the start of the last aligned clip (0 if none)."""
    norm = lambda x: re.sub(r"[^a-z]", "", x.lower())
    script = {norm(w) for w in text.split()}
    heard = [(norm(w), a, b) for w, a, b in _last_heard if a < 25]
    hits = [i for i, (w, a, b) in enumerate(heard) if w in {"narrator", "documentary", "unhurried", "engaged"} and w not in script]
    if not hits:
        return 0.0
    i = max(hits)
    run = sum(1 for w, a, b in heard[max(0, i - 12):i + 1] if w in _DIRECTION)
    return heard[i][2] + 0.05 if run >= 3 else 0.0

def _align(audio, text):
    """Word timings for a Gemini clip: a small free speech recogniser hears the clip, and the script's words
    are matched to what it heard (unmatched words are spread between their neighbours)."""
    import difflib
    global _asr
    if _asr is None:
        from faster_whisper import WhisperModel
        _asr = WhisperModel(setting("ALIGN_MODEL", "base.en"), device="cpu", compute_type="int8")
    a16 = np.interp(np.arange(0, len(audio), SR / 16000), np.arange(len(audio)), audio).astype(np.float32)
    segs, _ = _asr.transcribe(a16, language="en", word_timestamps=True, vad_filter=False)
    heard = [(w.word.strip(), w.start, w.end) for sg in segs for w in (sg.words or [])]
    global _last_heard
    _last_heard = heard
    norm = lambda x: re.sub(r"[^a-z0-9]", "", x.lower())
    script_words = text.replace("~", " ").split()
    sm = difflib.SequenceMatcher(None, [norm(w) for w in script_words], [norm(h[0]) for h in heard], autojunk=False)
    times = [None] * len(script_words)
    for a0, b0, n in sm.get_matching_blocks():
        for k in range(n):
            times[a0 + k] = (heard[b0 + k][1], heard[b0 + k][2])
    dur = len(audio) / SR
    matched = sum(t is not None for t in times) / max(1, len(times))
    # fill gaps by spreading between known neighbours
    i = 0
    while i < len(times):
        if times[i] is None:
            j = i
            while j < len(times) and times[j] is None:
                j += 1
            s0 = times[i - 1][1] if i > 0 else 0.0
            e0 = times[j][0] if j < len(times) else dur
            step = max(0.05, (e0 - s0) / (j - i))
            for k in range(i, j):
                times[k] = (s0 + (k - i) * step, s0 + (k - i + 1) * step)
            i = j
        else:
            i += 1
    return [[w, t[0], t[1]] for w, t in zip(script_words, times)], matched


def narrate(scenes, out_dir, voice=None, scene_gap=0.45):
    """scenes: [{n, text, mood}] -> writes voice.wav + words.json; returns timeline dict."""
    import soundfile as sf
    voice = voice or setting("VOICE", "am_michael")
    pieces, words, scene_times, t = [], [], [], 0.0
    rng = np.random.default_rng(int(setting("VOICE_SEED", "7")))
    human = setting("VOICE_HUMAN", "1") != "0"
    engine, check = setting("VOICE_ENGINE", "kokoro"), []
    if engine == "gemini":
        try:
            _gemini_models(__import__("os").environ["GEMINI_API_KEY"])
        except Exception as e:
            log("Gemini voice not reachable, using Kokoro:", e); engine = "kokoro"
    for s in scenes:
        base = moods.speed(s.get("mood"))
        start = t
        if engine == "gemini":
            audio = _gemini_say(s["text"].replace("~", "..."), s.get("mood"), out_dir / "gemini_cache")
            ws, matched = _align(audio, s["text"])
            if matched < 0.85:
                log(f"voice scene {s['n']}: only {matched:.0%} of words heard; regenerating once")
                audio = _gemini_say(s["text"].replace("~", "...") + " ", s.get("mood"), out_dir / "gemini_cache")
                ws, matched = _align(audio, s["text"])
            # Owner 1 Jan 2027: the voice sometimes reads our direction aloud ("Say calmly and clearly ... like a real
            # documentary narrator"). Find it in what the recogniser heard and cut everything up to its end.
            cut = _direction_end(s["text"])
            if cut:
                log(f"voice scene {s['n']}: removed read-out direction ({cut:.1f}s)")
                audio = audio[int(cut * SR):]
                ws, matched = _align(audio, s["text"])
            # Safety: cut anything spoken before the first / after the last script word (e.g. read-out directions)
            head = max(0.0, ws[0][1] - 0.15) if ws else 0.0
            tail = min(len(audio) / SR, ws[-1][2] + 0.35) if ws else len(audio) / SR
            if head > 0.6 or len(audio) / SR - tail > 0.8:
                log(f"voice scene {s['n']}: trimmed {head:.1f}s before / {len(audio) / SR - tail:.1f}s after the text")
                audio = audio[int(head * SR):int(tail * SR)]
                ws = [[w, a - head, b - head] for w, a, b in ws]
            check.append(matched)
            ws = [[w, a, b] for w, a, b in ws]
            audio, ws = _even_pace(audio, ws, s["n"])
        elif human:
            sents, _ = _sentences(s["text"])
            parts, ws, local = [], [], 0.0
            for i, sent in enumerate(sents):
                sp, pause = _delivery(sent, base, rng, sents[i + 1] if i + 1 < len(sents) else "")
                a, w = _speak(sent, voice, sp)
                ws += [[x, local + p, local + q] for x, p, q in w]
                gap_s = pause if i + 1 < len(sents) else 0.0
                parts += [a, np.zeros(int(SR * gap_s), np.float32)]
                local += len(a) / SR + gap_s
            audio = np.concatenate(parts)
        else:
            audio, ws = _speak(s["text"], voice, base)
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
    pitch = float(setting("VOICE_PITCH", "0.95")) if engine != "gemini" else 1.0
    deepen = f"asetrate={SR}*{pitch},aresample={SR},atempo={1 / pitch:.5f}," if pitch != 1.0 else ""
    tempo = float(setting("VOICE_TEMPO", "1.0"))  # owner 27 Dec 2026: narration 1.10x faster (pitch unchanged)
    speedup = f"atempo={tempo:.4f}," if abs(tempo - 1.0) > 0.001 else ""
    run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af", deepen + speedup + "bass=g=2:f=120,loudnorm=I=-16:TP=-1.5",
         "-ar", "48000", "-ac", "1", out_dir / "voice.wav"])
    raw.unlink()
    if speedup:  # every word and scene time moves with the faster voice, so pictures and subtitles stay in sync
        t /= tempo
        for w in words:
            w["s"], w["e"] = round(w["s"] / tempo, 3), round(w["e"] / tempo, 3)
        for sc in scene_times:
            sc["start"], sc["end"] = round(sc["start"] / tempo, 3), round(sc["end"] / tempo, 3)
    total_words = sum(len(s["text"].split()) for s in scenes)
    wpm = total_words / (t / 60)
    timeline = {"duration": round(t, 2), "wpm": round(wpm, 1), "scenes": scene_times,
                "voice": setting("GEMINI_VOICE", "Orus") if engine == "gemini" else voice, "engine": engine,
                "words_heard": round(min(check), 2) if check else None}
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
