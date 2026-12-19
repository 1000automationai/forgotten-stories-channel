"""Our own ambient score (no licence needed): a low drone whose colour follows each scene's mood,
soft stingers where the mood turns, silence just before the big moments. Mixed 12-15 dB under the voice."""
import numpy as np

from . import moods
from .common import log, run, setting

SR = 48000
BIG = {"grief", "danger", "wonder"}


def _drone(root, bright, secs, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(int(secs * SR)) / SR
    lfo = 0.5 + 0.5 * np.sin(2 * np.pi * (0.05 + 0.03 * rng.random()) * t)
    sig = np.zeros_like(t)
    for k, (mult, amp) in enumerate([(1, 1.0), (1.5, 0.45), (2, 0.35 * bright + 0.1), (3, 0.2 * bright), (4.0, 0.12 * bright)]):
        det = 1 + (rng.random() - 0.5) * 0.004
        sig += amp * np.sin(2 * np.pi * root * mult * det * t + rng.random() * 6.28)
    noise = rng.standard_normal(len(t))
    k = int(SR / 800)  # soft air noise, low-passed by a moving average
    noise = np.convolve(noise, np.ones(k) / k, mode="same") * (0.25 + 0.4 * bright)
    return ((sig / 2.2) * (0.6 + 0.4 * lfo) + noise * 0.3).astype(np.float32)


def _stinger(root, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(int(3.5 * SR)) / SR
    env = np.exp(-t * 1.3) * (1 - np.exp(-t * 40))
    s = sum(a * np.sin(2 * np.pi * root * 4 * m * t) for m, a in [(1, 1), (1.5, 0.5), (2.01, 0.3)])
    return (s * env * 0.6 + rng.standard_normal(len(t)) * env * 0.02).astype(np.float32)


def score(timeline, out_path, seed=7):
    import soundfile as sf
    total = timeline["duration"] + 2.0
    out = np.zeros(int(total * SR), np.float32)
    fade = int(2.5 * SR)
    prev = None
    for i, sc in enumerate(timeline["scenes"]):
        start = sc["start"]
        end = timeline["scenes"][i + 1]["start"] if i + 1 < len(timeline["scenes"]) else total
        root, bright = moods.music(sc["mood"])
        seg = _drone(root, bright, end - start + 2.5, seed + i)
        ramp = np.ones(len(seg), np.float32)
        ramp[:fade] = np.linspace(0, 1, fade)
        ramp[-fade:] = np.linspace(1, 0, fade)
        a = int(start * SR)
        b = min(len(out), a + len(seg))
        out[a:b] += (seg * ramp)[:b - a]
        if prev is not None and sc["mood"] != prev:
            if sc["mood"] in BIG:  # silence right before the big moment, then a stinger
                g0 = max(0, a - int(1.4 * SR))
                out[g0:a] *= np.linspace(1, 0, a - g0)
            st = _stinger(root, seed + 100 + i)
            e = min(len(out), a + len(st))
            out[a:e] += st[:e - a] * (1.0 if sc["mood"] in BIG else 0.5)
        prev = sc["mood"]
    out /= max(1e-6, np.abs(out).max())
    raw = out_path.with_suffix(".raw.wav")
    sf.write(raw, out * 0.8, SR)
    run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af", "lowpass=f=2400,highpass=f=35,loudnorm=I=-24:TP=-3",
         "-ar", "48000", "-ac", "2", out_path])
    raw.unlink()
    log("score written", out_path.name)
    return out_path


def mix(voice_wav, music_wav, out_path):
    """Voice at -16 LUFS, music ~13 dB under it and ducked further while words are spoken; final -14 LUFS."""
    under = float(setting("MUSIC_UNDER_DB", "13"))
    gain = -(under - 8)  # music file is at -24 LUFS, voice at -16 -> 8 dB already under
    run(["ffmpeg", "-v", "error", "-y", "-i", voice_wav, "-i", music_wav, "-filter_complex",
         f"[1:a]volume={gain}dB[m];[0:a]aformat=channel_layouts=stereo,asplit[v][key];"
         "[m][key]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=600[md];"
         "[v][md]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11",
         "-ar", "48000", "-ac", "2", out_path])
    return out_path
