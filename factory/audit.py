"""Checks before the owner sees anything (SOP Part E2 + Part D4), done by free Gemini acting as an independent
reviewer that did not make the video. Writes SYNC-AUDIT.md, RISK-REPORT.md, SELF-SCORE in the Proof folder."""
import math

from .common import ask, log, rulebook, run
from .visuals import contact_sheet


def frame_at(video, t, path):
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0, t):.2f}", "-i", video, "-frames:v", 1, "-vf", "scale=640:-2",
         path])
    return path


def sync_audit(picture, shots, words, folder, work):
    proof = folder / "Proof"
    (work / "tiles").mkdir(exist_ok=True)
    tiles, flags = [], []
    for sh in shots:
        d = sh["end"] - sh["start"]
        spoken = " ".join(w["w"] for w in words if sh["start"] <= w["s"] < sh["end"])
        if d > 6.5 and spoken:
            flags.append((sh["id"], f"{sh['start']:.1f}s", f"shot lasts {d:.1f}s (max 5)"))
        f = frame_at(picture, (sh["start"] + sh["end"]) / 2, work / "tiles" / f"{sh['id']}.jpg")
        tiles.append((f"{sh['id']} {sh['start']:.0f}s", str(f.relative_to(folder)), spoken or "(no words)"))
    ai_flags = []
    for k in range(0, len(tiles), 16):
        sheet = contact_sheet(tiles[k:k + 16], folder, proof / f"sync-sheet-{k // 16 + 1:02d}.jpg")
        res = ask("Each tile is one shot of a history documentary: the picture on screen (id + time in red) and the "
                  "words spoken during that shot. Flag ONLY tiles where the picture does not show what the words "
                  "talk about (a named person, place, object, date or action is missing or wrong), or where the "
                  "picture shows gore/bodies/extremist symbols.\n"
                  'Return JSON {"flags":[{"tile":"s012 34s","problem":""}]}',
                  images=[sheet], kind="check", temperature=0.1)
        ai_flags += res.get("flags", [])
    lines = ["# Sync audit (SOP Part E2)", "",
             f"Shots: {len(shots)} · flagged by rules: {len(flags)} · flagged by picture check: {len(ai_flags)}", "",
             "| Shot | Time | Problem |", "|---|---|---|"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in flags]
    lines += [f"| {f.get('tile')} | | {f.get('problem')} |" for f in ai_flags]
    lines += ["", "Contact sheets: sync-sheet-*.jpg in this folder."]
    (proof / "SYNC-AUDIT.md").write_text("\n".join(lines))
    log(f"sync audit: {len(flags)} rule flags, {len(ai_flags)} picture flags")
    return flags, ai_flags


def risk_review(final, script, meta_text, folder, work, duration, every=20.0):
    proof = folder / "Proof"
    (work / "tiles").mkdir(exist_ok=True)
    tiles = []
    for k in range(int(math.ceil(duration / every))):
        t = k * every + 1
        tiles.append((f"{int(t // 60)}:{int(t % 60):02d}", str(frame_at(final, t, work / "tiles" / f"r{k}.jpg")
                                                              .relative_to(folder)), ""))
    sheets = [contact_sheet(tiles[i:i + 24], folder, proof / f"review-frames-{i // 24 + 1:02d}.jpg", cols=6, w=320, h=180)
              for i in range(0, len(tiles), 24)]
    transcript = "\n".join(f"[{s['n']}] {s['text']}" for s in script["scenes"])
    res = ask(
        "You are YouTube's monetization reviewer for this channel (SOP Part D4). You did NOT make this video. Check: "
        "A inauthentic/repetitive (real story arc? visuals match narration?), B advertiser-friendly (blood, gore, "
        "bodies, executions, extremist symbols, profanity, sensational tragedy), C title/description/thumbnail "
        "honest and not misleading, D copyright (only credited archive, own music, AI labelled), E AI and real "
        "people (labels, no living or famous people recreated), F facts hedged as needed, G religion/politics neutral. "
        "Use the frames (time stamps in red) and the transcript.\n"
        'Return JSON {"verdict":"PASS|PASS WITH NOTES|FIX FIRST","rows":[{"time":"","what":"","rule":"","severity":'
        '"RED|AMBER|GREEN","fix":""}],"self_score":{"hook":0,"sync":0,"pacing":0,"captions":0,"sound":0,"accuracy":0,'
        '"look":0}}\n\n'
        f"TRANSCRIPT:\n{transcript}\n\nMETADATA:\n{meta_text[:6000]}", images=sheets, system=rulebook(), temperature=0.1)
    rows = res.get("rows", [])
    md = [f"# Risk report (SOP Part D4) — verdict: **{res.get('verdict')}**", "",
          "| Time | What | Rule | Severity | Fix |", "|---|---|---|---|---|"]
    md += [f"| {r.get('time')} | {r.get('what')} | {r.get('rule')} | {r.get('severity')} | {r.get('fix')} |" for r in rows]
    md += ["", f"Self-score (fix anything under 8): {res.get('self_score')}"]
    (proof / "RISK-REPORT.md").write_text("\n".join(md))
    log("risk review:", res.get("verdict"))
    return res
