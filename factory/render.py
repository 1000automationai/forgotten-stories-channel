import re
"""Editing: every shot always moving, mood colour grade, grain, honest labels, cards, karaoke subtitles,
picture change 0.12 s before each sentence (SOP Part E). Free: ffmpeg on GitHub's computer."""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import moods
from .common import FONT, log, run, setting

W, H, FPS = 1920, 1080, 30
BIG_W, BIG_H = 2304, 1296
GOLD = (212, 175, 55)
LEAD = 0.12


def _font(size):
    return ImageFont.truetype(FONT, size)


def _cover(im, w, h, crop=0):
    """Fill w x h; crop>0 picks a tighter, shifted region so a reused picture looks like a new shot."""
    im = im.convert("RGB")
    zoom = 1.0 + 0.28 * (crop % 3 > 0)
    s = max(w / im.width, h / im.height) * zoom
    im = im.resize((max(w, round(im.width * s)), max(h, round(im.height * s))), Image.LANCZOS)
    spots = [(0.5, 0.5), (0.25, 0.35), (0.75, 0.6), (0.4, 0.7), (0.6, 0.3)]
    fx, fy = spots[crop % len(spots)]
    l, t = int((im.width - w) * fx), int((im.height - h) * fy)
    return im.crop((l, t, l + w, t + h))


def _board(im, crop, seed):
    """'Print on the board' look: picture as an aged print with a white border, slightly tilted, on a dark board."""
    rnd = random.Random(seed)
    bg = Image.new("RGB", (BIG_W, BIG_H), (22, 20, 18))
    tex = Image.effect_noise((BIG_W // 4, BIG_H // 4), 18).convert("RGB").resize((BIG_W, BIG_H))
    bg = Image.blend(bg, tex, 0.12)
    pic = _cover(im, 1500, 900, crop) if crop else _fit(im, 1500, 900)
    pic = Image.blend(pic, Image.new("RGB", pic.size, (112, 92, 64)), 0.12)  # warm aged tint
    framed = Image.new("RGB", (pic.width + 40, pic.height + 40), (236, 230, 216))
    framed.paste(pic, (20, 20))
    framed = framed.rotate(rnd.uniform(-2.2, 2.2), expand=True, fillcolor=(22, 20, 18), resample=Image.BICUBIC)
    shadow = Image.new("L", framed.size, 0)
    shadow.paste(180, (0, 0, framed.width, framed.height))
    bg.paste((0, 0, 0), ((BIG_W - framed.width) // 2 + 18, (BIG_H - framed.height) // 2 + 22),
             shadow.filter(ImageFilter.GaussianBlur(25)))
    bg.paste(framed, ((BIG_W - framed.width) // 2, (BIG_H - framed.height) // 2))
    return bg


def _fit(im, w, h):
    im = im.convert("RGB")
    s = min(w / im.width, h / im.height)
    return im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)


def card(shot, path):
    """Name / date / quote / text cards: dark background, small label, big text, thin gold underline."""
    img = Image.new("RGB", (BIG_W, BIG_H), (16, 16, 20))
    tex = Image.effect_noise((BIG_W // 4, BIG_H // 4), 14).convert("RGB").resize((BIG_W, BIG_H))
    img = Image.blend(img, tex, 0.08)
    d = ImageDraw.Draw(img)
    kind = (shot.get("kind") or "text").lower()
    title = (shot.get("title") or "").strip()
    sub = (shot.get("sub") or "").strip()
    label = {"date": "WHEN", "name": "WHO", "quote": "IN THEIR WORDS", "map": "WHERE"}.get(kind, "")
    size = 150 if len(title) < 18 else 110 if len(title) < 32 else 80
    if kind == "quote":
        title = "“" + title.strip("\"“”") + "”"
        size = min(size, 96)
    lines, cur = [], ""
    for word in title.split():
        test = (cur + " " + word).strip()
        if d.textlength(test, font=_font(size)) > BIG_W * 0.78 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = test
    lines.append(cur)
    total = len(lines) * (size + 20)
    y = (BIG_H - total) // 2
    if label:
        d.text((BIG_W // 2, y - 90), label, font=_font(46), fill=GOLD, anchor="mm")
    for line in lines:
        d.text((BIG_W // 2, y + size // 2), line, font=_font(size), fill=(240, 236, 228), anchor="mm")
        y += size + 20
    lw = min(BIG_W * 0.5, max(d.textlength(l, font=_font(size)) for l in lines))
    d.line([(BIG_W / 2 - lw / 2, y + 10), (BIG_W / 2 + lw / 2, y + 10)], fill=GOLD, width=6)
    if sub:
        d.text((BIG_W // 2, y + 70), sub, font=_font(52), fill=(190, 186, 176), anchor="mm")
    img.save(path)
    return path


BANG = re.compile(r"\b(explo\w*|bomb\w*|shell(s|ed|ing)?|artillery|blast\w*|gunfire|fired|firing|shot|shots|bang|boom)\b", re.I)


def _camera(m, frames, seed, words=""):
    """zoompan expressions per mood camera style: always moving, never frozen.
    Owner rule (31 Dec 2026): no constant shaking. A short jolt (about 2 s) only when the line names a bang."""
    rnd = random.Random(seed)
    cam = moods.camera(m)
    n = max(frames, 1)
    zin = f"1.0+0.10*on/{n}"
    zout = f"1.10-0.10*on/{n}"
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if cam in ("push", "creep", "steady"):
        z = zin if rnd.random() < 0.7 else zout
        return z, cx, cy
    if cam in ("drift", "relaxed", "lively"):
        d = rnd.choice([1, -1])
        return "1.08", f"(iw-iw/zoom)*({0.5 - 0.4 * d}+{0.8 * d}*on/{n})", cy
    if cam == "shake":
        if BANG.search(words or ""):
            j = 2 * FPS
            return (f"1.06+0.03*on/{n}", f"{cx}+9*sin(on*1.7)*lt(on,{j})*(1-on/{j})",
                    f"{cy}+7*cos(on*2.3)*lt(on,{j})*(1-on/{j})")
        return zin, cx, cy
    return f"1.02+0.04*on/{n}", cx, cy  # still / heavy: very slow


def _textfile(work, name, text):
    p = work / f"{name}.txt"
    p.write_text(text)
    return str(p).replace(":", "\\:")


def segment(shot, folder, work, idx, show_caption):
    d = max(0.5, shot["end"] - shot["start"])
    frames = max(1, round(d * FPS))
    out = work / "seg" / f"{idx:04d}.mp4"
    out.parent.mkdir(exist_ok=True)
    if shot.get("type") == "film":  # real film keeps its own light (the mood grade made it murky)
        grade = "eq=contrast=1.10:brightness=0.03,vignette=PI/6"
    else:
        grade = moods.grade(shot["mood"]) + ",noise=alls=7:allf=t,vignette=PI/5"
    label = shot.get("label", "")
    caption = ""
    if show_caption and shot.get("credit") and shot.get("type") == "archive":  # never an archive credit on an AI picture
        c = shot["credit"]
        title = re.sub(r"\.(jpe?g|png|tiff?|gif|djvu|pdf|webm|ogv)$", "", c.get("title", ""), flags=re.I)
        title = re.sub(r"\s*\b[a-z]{2,4}[ .]?\d[a-z0-9]{4,}\b|\s*\(\d{5,}\)|_", " ", title).strip(" -.,")  # catalog codes
        caption = " · ".join(x for x in [title[:50], c.get("date", "")[:12], c.get("artist", "")[:30]] if x)
    draw = ""
    if label:
        draw += (f",drawtext=fontfile={FONT}:textfile={_textfile(work, f'l{idx}', label)}:fontsize=30:"
                 "fontcolor=white@0.85:x=48:y=48:box=1:boxcolor=black@0.45:boxborderw=10")
    if caption:
        draw += (f",drawtext=fontfile={FONT}:textfile={_textfile(work, f'c{idx}', caption.upper())}:fontsize=28:"
                 "fontcolor=white@0.9:x=48:y=h-150:box=1:boxcolor=black@0.5:boxborderw=10")
    if shot.get("kind") == "clip":
        src = folder / shot["file"]
        clip_len = float(shot.get("clip_seconds", 5.0))
        # real archive film plays at its true speed (slow motion would look fake); AI clips may stretch a little
        stretch = 1.0 if shot.get("type") == "film" else min(1.6, max(1.0, d / clip_len))
        vf = (f"setpts={stretch:.3f}*PTS,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"zoompan=z='1.0+0.05*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS},"
              + grade + draw)
        cmd = ["ffmpeg", "-v", "error", "-y", "-stream_loop", "3", "-ss", f"{shot.get('clip_offset', 0.0):.2f}", "-i", src,
               "-vf", vf, "-frames:v", frames, "-an"]
    else:
        if shot["type"] == "card" or not shot.get("file"):
            base = card(shot, work / f"card_{idx}.png")
        else:
            im = Image.open(folder / shot["file"])
            # owner 27 Dec 2026: the "photo on a dark board" look felt cheap; full-screen unless switched back on
            look_board = setting("BOARD_LOOK", "0") == "1" and (shot["type"] == "archive" and idx % 2 == 1 or shot["type"] == "ai" and idx % 3 == 2)
            pic = _board(im, shot.get("crop", 0), idx) if look_board else _cover(im, BIG_W, BIG_H, shot.get("crop", 0))
            base = work / f"base_{idx}.jpg"
            pic.save(base, quality=93)
        z, x, y = _camera(shot["mood"], frames, idx, shot.get("words", ""))
        vf = f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={FPS}," + grade + draw
        cmd = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", base, "-vf", vf, "-frames:v", frames]
    run(cmd + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", FPS, out])
    return out


def timeline_shots(shots, total):
    """Picture changes 0.12 s before each sentence; first shot starts at 0, last runs to the end of the audio."""
    shots = sorted(shots, key=lambda s: s["start"])
    for i, s in enumerate(shots):
        s["start"] = 0.0 if i == 0 else max(0.0, s["start"] - LEAD)
    for i in range(len(shots) - 1):
        shots[i]["end"] = shots[i + 1]["start"]
    shots[-1]["end"] = total
    return shots


def render_video(plan, folder, work, total, only=None):
    """Builds the picture track (no subtitles yet). only=(t0, t1) renders just that window (preview)."""
    shots = timeline_shots(plan["shots"], total)
    seen, segs, played = set(), [], {}
    for i, sh in enumerate(shots):
        if sh.get("kind") == "clip":  # the same film on two shots in a row continues instead of starting again
            sh["clip_offset"] = played.get(sh.get("file"), 0.0) % max(float(sh.get("clip_seconds", 5.0)) - 1.0, 1.0)
            played[sh.get("file")] = played.get(sh.get("file"), 0.0) + (sh["end"] - sh["start"])
        if only and (sh["end"] < only[0] or sh["start"] > only[1]):
            continue
        first = sh.get("file") not in seen
        seen.add(sh.get("file"))
        segs.append(segment(sh, folder, work, i, first))
        if i % 25 == 0:
            log(f"rendered shot {i + 1}/{len(shots)}")
    lst = work / "segments.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    out = work / "picture.mp4"
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])
    return out, shots


# ------------------------------------------------------------------ karaoke subtitles
def _ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def subtitles(words, path, offset=0.0, vertical=False, max_words=5):
    size, margin = (78, 420) if vertical else (74, 70)  # bigger, easier to read (owner 27 Dec 2026)
    resx, resy = (1080, 1920) if vertical else (W, H)
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 0\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding\n"
            "Style: K,Anton,%d,&H0037AFD4,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,4,1,2,60,60,%d,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            % (resx, resy, size, margin))
    lines, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or w["s"] - cur[-1]["e"] > 0.6 or w["e"] - cur[0]["s"] > 2.8):
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    ev = []
    for ln in lines:
        parts = []
        for k, w in enumerate(ln):
            nxt = ln[k + 1]["s"] if k + 1 < len(ln) else w["e"]
            cs = max(1, round((nxt - w["s"]) * 100))
            txt = w["w"].replace("{", "").replace("}", "")
            parts.append(f"{{\\k{cs}}}{txt}")
        ev.append(f"Dialogue: 0,{_ass_time(ln[0]['s'] - offset)},{_ass_time(ln[-1]['e'] - offset + 0.15)},K,,0,0,0,,"
                  + " ".join(parts))
    Path(path).write_text(head + "\n".join(ev) + "\n")
    return path


def finish(picture, audio, subs, out):
    fonts = str(Path(FONT).parent)
    run(["ffmpeg", "-v", "error", "-y", "-i", picture, "-i", audio, "-vf", f"ass={subs}:fontsdir={fonts}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-af", "apad", "-c:a", "aac", "-b:a", "192k",
         "-shortest", "-movflags", "+faststart", out])
    return out
