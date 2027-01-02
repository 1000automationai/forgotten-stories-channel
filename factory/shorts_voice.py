"""Voice for hand-written Shorts (owner rule 2 Jan 2027): each Short is its own script, same narrator and TTS model.
Reads videos/<folder>/shorts/shorts.json, writes _work/shorts/short<n>/voice.wav + words.json (word timings)."""
import json
import sys

from . import voice
from .common import VIDEOS, log


def main(folder):
    d = VIDEOS / folder
    spec = json.loads((d / "shorts" / "shorts.json").read_text())
    for s in spec["shorts"]:
        out = d / "_work" / "shorts" / f"short{s['n']}"
        out.mkdir(parents=True, exist_ok=True)
        # cache lives in the shared _work/gemini_cache so parts are never made twice
        timeline, words = voice.narrate([{"n": s["n"], "text": s["text"], "mood": "tense"}], out)
        (out / "words.json").write_text(json.dumps(words))
        (out / "timeline.json").write_text(json.dumps(timeline))
        log(f"short {s['n']}: {timeline['duration']:.1f}s, {timeline.get('wpm')} wpm")


if __name__ == "__main__":
    main(sys.argv[1])
