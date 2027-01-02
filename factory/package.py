"""Shorts (4), thumbnails (3 variants), titles, description with chapters + SOURCES + CREDITS, tags."""
import csv
import random

from PIL import Image, ImageDraw, ImageFilter

from . import render, voice
from .common import FONT, ask, log, rulebook, run, setting

VW, VH = 1080, 1920


def _short_frame_text(lines, path):
    """Transparent overlay: two-line hook headline (white + amber) at the top."""
    img = Image.new("RGBA", (VW, VH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = 170
    for k, line in enumerate(lines[:2]):
        f = render._font(88 if len(line) < 16 else 70)
        d.text((VW // 2, y), line.upper(), font=f, anchor="mm", fill=(255, 255, 255) if k == 0 else (255, 179, 0),
               stroke_width=6, stroke_fill=(0, 0, 0))
        y += 110
    img.save(path)
    return path


def _end_card(path):
    img = Image.new("RGB", (VW, VH), (14, 14, 18))
    d = ImageDraw.Draw(img)
    d.text((VW // 2, 820), "FULL STORY ▶", font=render._font(110), anchor="mm", fill=(255, 179, 0))
    d.text((VW // 2, 960), "tap the video link", font=render._font(70), anchor="mm", fill=(240, 240, 240))
    d.text((VW // 2, 1150), "Subscribe for more forgotten stories", font=render._font(54), anchor="mm",
           fill=(190, 190, 190))
    img.save(path)
    return path


def pick_shorts(script, timeline, words):
    listing = "\n".join(f"[{w['s']:.1f}] {w['w']}" for w in words[::4])
    res = ask(
        f"Pick {setting('SHORTS', '4')} YouTube Shorts from this documentary. Each is one complete mini-story or "
        "surprising fact, 30–50 seconds of the narration (use start/end seconds from the timed words), standalone "
        "(no 'as we saw'). For each: a 2-line hook headline (max 4 words per line), a one-sentence SPOKEN hook for the "
        "first second (new words, not in the segment), a title with #shorts.\n"
        'Return JSON {"shorts":[{"start":0,"end":0,"headline":["",""],"spoken_hook":"","title":""}]}\n\n'
        f"TIMED WORDS (every 4th word):\n{listing}", system=rulebook(), kind="check", temperature=0.6)
    return res.get("shorts", [])[:int(setting("SHORTS", "4"))]


def make_short(k, sh, picture, mix_wav, words, work, out_dir):
    total = float(words[-1]["e"]) if words else 0.0
    t0, t1 = float(sh["start"]), float(sh["end"])
    if total:
        t0 = max(0.0, min(t0, total - 20))
    if t1 - t0 < 15:  # a bad pick (end before start, or too short) would make ffmpeg run over the whole film
        t1 = t0 + 45
    t1 = min(t1, t0 + 52, total or t1)
    sw = work / f"short{k}"
    sw.mkdir(exist_ok=True)
    timeline, hook_words = voice.narrate([{"n": 0, "text": sh["spoken_hook"], "mood": "curious"}], sw, scene_gap=0.15)
    hook_wav = (sw / "voice.wav").rename(sw / "hook.wav")
    hook_len = timeline["duration"]
    voice.narrate([{"n": 0, "text": "Full story? Tap the video link.", "mood": "curious"}], sw, scene_gap=0.1)
    end_vo = (sw / "voice.wav").rename(sw / "end.wav")
    overlay = _short_frame_text(sh["headline"], sw / "head.png")
    endc = _end_card(sw / "endcard.png")
    first = sw / "first.jpg"
    run(["ffmpeg", "-v", "error", "-y", "-ss", t0, "-i", picture, "-frames:v", 1, first])
    seg_words = [dict(w, s=w["s"] - t0 + hook_len, e=w["e"] - t0 + hook_len) for w in words if t0 <= w["s"] < t1]
    render.subtitles(hook_words + seg_words, sw / "subs.ass", vertical=True, max_words=3)
    body = t1 - t0
    fw, fh = 1674, 942  # picture shown 1.55x wide in the middle of the vertical frame
    punch = f"zoompan=z='1+0.12*mod(floor(on/75),2)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={fw}x{fh}:fps=30"
    vid = sw / "body.mp4"
    for attempt, motion in enumerate((punch, "null")):  # 1 Jan 2027: one Short's zoom step hung for 20 min; retry without it
        try:
            run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-t", hook_len, "-i", first, "-ss", t0, "-t", body, "-i",
                 picture, "-i", overlay, "-filter_complex",
                 f"[0:v]fps=30,format=yuv420p[h0];[1:v]fps=30,format=yuv420p[b0];[h0][b0]concat=n=2:v=1[src];"
                 f"[src]split[a][b];[a]scale={VW}:{VH}:force_original_aspect_ratio=increase,crop={VW}:{VH},boxblur=30[bg];"
                 f"[b]scale={fw}:{fh},{motion}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-80[v0];"
                 f"[v0][2:v]overlay=0:0:enable='lt(t,{hook_len + 6:.2f})'[v]",
                 "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", 30,
                 "-t", hook_len + body, vid], timeout=900)
            break
        except Exception as e:
            log(f"short {k + 1}: picture step failed ({str(e)[:80]}), {'retrying without zoom' if attempt == 0 else 'giving up'}")
            if attempt:
                raise
    endv = sw / "end.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", endc, "-t", 2.5, "-vf", "fps=30,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", endv])
    lst = sw / "list.txt"
    lst.write_text(f"file '{vid.resolve()}'\nfile '{endv.resolve()}'\n")
    joined = sw / "joined.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])
    aud = sw / "audio.wav"
    run(["ffmpeg", "-v", "error", "-y", "-i", hook_wav, "-ss", t0, "-t", body, "-i", mix_wav, "-i", end_vo,
         "-filter_complex", "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[h];"
         "[1:a]aformat=sample_rates=48000:channel_layouts=stereo[m];"
         "[2:a]aformat=sample_rates=48000:channel_layouts=stereo[e];"
         "[h][m][e]concat=n=3:v=0:a=1,loudnorm=I=-14:TP=-1.5", "-ar", "48000", aud])
    out = out_dir / f"SHORT_{k + 1}.mp4"
    render.finish(joined, aud, sw / "subs.ass", out)
    log("short ready", out.name)
    return out


def thumbnails(plan, folder, out_dir, script):
    res = ask(
        f"Video: {script['topic']}. Title options: {script.get('title_options')}. Write 3 thumbnail texts (max 4 words "
        "each, a NEW hook that is not the title). Then choose the best picture for each from the list (one focal "
        "point: one face or one object; dramatic; no gore; never a famous person's photo).\n"
        'Return JSON {"thumbs":[{"text":"","shot_id":""}]}\n\nPICTURES:\n' +
        "\n".join(f"{s['id']} ({s['type']}, {s['mood']}): {s['words'][:90]}" for s in plan["shots"]
                  if s.get("file") and s.get("kind") != "clip")[:12000],
        system=rulebook(), kind="check")
    pics = [s for s in plan["shots"] if s.get("file") and s.get("kind") != "clip"]
    if not pics:
        return []
    by_id = {s["id"]: s for s in pics}
    outs = []
    thumbs = res.get("thumbs", []) if isinstance(res, dict) else (res if isinstance(res, list) else [])
    for k, t in enumerate(thumbs[:3]):  # 30 Dec: the AI sometimes answers with a bare list
        if not isinstance(t, dict):
            continue
        s = by_id.get(t.get("shot_id")) or random.choice(pics)
        im = render._cover(Image.open(folder / s["file"]), 1280, 720)
        im = Image.blend(im, Image.new("RGB", im.size, (0, 0, 0)), 0.15).filter(ImageFilter.UnsharpMask(2, 80))
        d = ImageDraw.Draw(im)
        words = t.get("text", "").upper().split()
        lines = [" ".join(words[:2]), " ".join(words[2:4])] if len(words) > 2 else [" ".join(words)]
        y = 420 if len(lines) == 2 else 540  # 1 Jan 2027: the second line was cut off at the bottom edge
        for j, line in enumerate(lines):
            d.text((60, y + j * 125), line, font=render._font(120), fill=(255, 255, 255) if j == 0 else (255, 200, 0),
                   stroke_width=8, stroke_fill=(0, 0, 0))
        p = out_dir / f"thumbnail_{'ABC'[k]}.jpg"
        im.save(p, quality=92)
        outs.append(p)
    return outs


def metadata(script, timeline, folder, out_dir, credits, shorts):
    chapters_at = [f"{int(s['start'] // 60)}:{int(s['start'] % 60):02d} scene {s['n']}" for s in timeline["scenes"]]
    sources = []
    with open(folder / "CLAIMS.csv") as f:
        for row in csv.DictReader(f):
            for src in (row["source_1"], row["source_2"]):
                if src and src not in sources and row["tier"] in ("1", "2"):
                    sources.append(src)
    res = ask(
        f"Write YouTube metadata for this documentary. Topic: {script['topic']}. Angle: {script.get('angle')}. "
        f"Title ideas: {script.get('title_options')}.\nScene start times: {chapters_at}\nScenes: "
        + str([s["text"][:200] for s in script["scenes"]]) +
        "\nGive: 5 titles (rulebook patterns, under 70 characters), a description (first 2 lines = keyword-rich hook, "
        "then a short story paragraph, then 6–10 CHAPTERS with evocative names at real scene start times — first at "
        "0:00 — then a 'What is not known' line), 15–20 tags, a pinned comment question.\n"
        'Return JSON {"titles":[""],"description":"","chapters":["0:00 ..."],"tags":[""],"pinned_comment":""}',
        system=rulebook(), kind="check")
    credit_lines = [f"- {c['title']} — {c.get('artist') or 'unknown'} — {c['licence']} — {c.get('page')}" for c in credits]
    desc = (res.get("description", "") + "\n\nCHAPTERS\n" + "\n".join(res.get("chapters", [])) +
            "\n\nSOURCES\n" + "\n".join(f"- {s}" for s in sources[:15]) +
            "\n\nSpotted an error? Tell us in the comments — corrections are pinned."
            "\n\nThis video uses AI-generated recreations (labelled AI RECREATION on screen) together with real archive "
            f"pictures. Narration voice: {'Google Gemini text-to-speech' if timeline.get('engine') == 'gemini' else 'Kokoro (open-source AI voice)'}. Music: original score.\n"
            "\nPICTURE CREDITS\n" + "\n".join(credit_lines))
    text = ("TITLE OPTIONS\n" + "\n".join(f"{i + 1}. {t}" for i, t in enumerate(res.get("titles", []))) +
            "\n\nDESCRIPTION\n" + desc + "\n\nTAGS\n" + ", ".join(res.get("tags", [])) +
            "\n\nPINNED COMMENT\n" + res.get("pinned_comment", "") +
            "\n\nSHORTS\n" + "\n".join(f"SHORT_{i + 1}: {s.get('title')}" for i, s in enumerate(shorts)) +
            "\n\nUPLOAD CHECKLIST (SOP)\n- Altered or synthetic content: YES\n- Unlisted first, owner review, then "
            "schedule 2:00 PM New York\n- Add subtitles, end screen, playlist; Shorts: Related video = this video\n")
    (out_dir / "title-description-tags.txt").write_text(text)
    (folder / "Proof" / "CREDITS.md").write_text("# Credits\n\n" + "\n".join(credit_lines) +
                                                 "\n- Music: original synthesised score (factory/music.py)\n"
                                                 "- Voice: Kokoro (Apache-2.0)\n- AI pictures: Z-Image-Turbo, "
                                                 "Qwen-Image-Edit, LTX-2.5 on Modal\n")
    return res
