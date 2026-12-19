"""Emails the owner (via a GitHub Issue) when a script or a video is ready."""
import json
import os
import sys

from .common import VIDEOS, notify, read_json, run_link


def release_link(tag):
    repo = os.getenv("GITHUB_REPOSITORY", "")
    return f"https://github.com/{repo}/releases/tag/{tag}"


def script_ready(folder):
    s = read_json(VIDEOS / folder / "script.json")
    repo = os.getenv("GITHUB_REPOSITORY", "")
    notify(f"Script ready: {s['topic']}",
           f"**{s['topic']}** — {s.get('words')} words, about {s.get('narration_minutes', '?')} min "
           f"({s.get('wpm', '?')} words/min).\n\n"
           f"1. Read the script: https://github.com/{repo}/blob/main/videos/{folder}/SCRIPT.md\n"
           f"2. Listen to the audio-only test: {release_link('script-' + folder)}\n"
           f"3. Editor scores: {s.get('scores')}\n\n"
           f"**Next:** if you want Claude's polish, tell Claude: *polish the Forgotten Stories script {folder}*. "
           f"Then Actions → **Build video** → folder `{folder}` → mode `preview` (hardest 15 s + voice check), "
           f"then mode `full`.\n\nRun log: {run_link()}")


def video_ready(folder, mode):
    d = VIDEOS / folder
    r = read_json(d / "Proof" / "report.json") or read_json(d / "Preview" / "report.json") or {}
    tag = ("preview-" if mode == "preview" else "video-") + folder
    if mode == "preview":
        body = (f"Preview of **{folder}** is ready: the hardest 15 seconds + 3 voices reading the same lines.\n\n"
                f"Watch and listen: {release_link(tag)}\n\nIf it looks right, run **Build video** again with mode "
                f"`full`.\n\nDetails: {json.dumps(r, default=str)[:1500]}")
    else:
        body = (f"**{folder}** is built.\n\n- Verdict of the monetization check: **{r.get('verdict')}**\n"
                f"- Length: {r.get('minutes')} min · {r.get('shots')} shots · {r.get('archive_pictures')} archive "
                f"pictures · {r.get('ai_stills')} AI pictures · {r.get('ai_clips')} AI clips\n"
                f"- Estimated Modal cost: ${r.get('modal_estimate_usd')}\n- Shorts: {r.get('shorts')}\n"
                f"- Self-score: {r.get('self_score')}\n\nDownload everything: {release_link(tag)}\n"
                f"Read Proof/RISK-REPORT.md and Proof/SYNC-AUDIT.md in the Proof zip before uploading.\n\n"
                f"Upload as **Unlisted** first (SOP), watch it, then schedule.\n\nRun log: {run_link()}")
    notify(("Preview ready: " if mode == "preview" else "Video ready: ") + folder, body)


if __name__ == "__main__":
    kind, folder = sys.argv[1], sys.argv[2]
    if kind == "script":
        script_ready(folder)
    else:
        video_ready(folder, sys.argv[3] if len(sys.argv) > 3 else "full")
