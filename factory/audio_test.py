"""Audio-only test of the script (rulebook: owner approves the story by ear before any picture is made)."""
import sys

from . import music, voice
from .common import VIDEOS, log, read_json, run


def main(folder):
    d = VIDEOS / folder
    work = d / "_work"
    work.mkdir(exist_ok=True)
    script = read_json(d / "script.json")
    timeline, _ = voice.narrate(script["scenes"], work)
    music.score(timeline, work / "score.wav")
    music.mix(work / "voice.wav", work / "score.wav", work / "mix.wav")
    out = work / "audio-test.mp3"
    run(["ffmpeg", "-v", "error", "-y", "-i", work / "mix.wav", "-b:a", "128k", out])
    script["narration_minutes"] = round(timeline["duration"] / 60, 1)
    script["wpm"] = timeline["wpm"]
    (d / "script.json").write_text(__import__("json").dumps(script, indent=1, ensure_ascii=False))
    log("audio test:", out, f"{timeline['duration'] / 60:.1f} min, {timeline['wpm']} wpm")
    return out


if __name__ == "__main__":
    main(sys.argv[1])
