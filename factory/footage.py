"""Real archive film: find it, cut the right moments, restore and AI-upscale it ourselves.

Owner's rule (27 Dec 2026, SCRIPT-RULEBOOK "REAL ARCHIVE FOOTAGE IN EVERY VIDEO"):
  * only footage we may use free: public domain / CC0 / CC BY / CC BY-SA, from the original archive copy
    (never other channels' or other people's restored, upscaled or colorized versions);
  * we restore it ourselves (Real-ESRGAN, free, CPU) and never change what the film shows;
  * every clip keeps its source + licence in footage/SOURCES.csv and gets an "ARCHIVE FILM" label.

Command line (used by the GitHub workflows):
  python -m factory.footage find SPEC.json OUTDIR        search, download, pick moments, cut raw clips
  python -m factory.footage upscale RAWDIR OUTDIR i n    upscale part i of n (so 20 free runners share the work)
  python -m factory.footage compare RAWDIR UPDIR OUTDIR  before/after videos + a contact sheet for the owner
"""
import csv
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

COMMONS = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "ForgottenStoriesFactory/1.2 (https://github.com/1000automationai/forgotten-stories-channel; "
                    "educational history channel) python-requests"}
OK_LICENCE = re.compile(r"(public domain|^pd|cc0|cc[- ]by(-sa)?[- ]?\d|cc[- ]by(-sa)?$|no restrictions)", re.I)
BAD_LICENCE = re.compile(r"(\bnc\b|-nc|\bnd\b|-nd|non-?commercial|no ?deriv|fair use|copyrighted)", re.I)
# other people's restorations are never used: we restore the original ourselves
NOT_ORIGINAL = re.compile(r"(upscal|colori[sz]|4k|8k|remaster|restored by|ai[- ]enhanc|60 ?fps|interpolat)", re.I)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def log(*a):
    print(*a, flush=True)


def clean(html):
    return re.sub(r"\s+", " ", re.sub("<[^>]+>", " ", html or "")).strip()


# ------------------------------------------------------------------ search
def commons_videos(query, n=12):
    """Videos on Wikimedia Commons with a free licence (many US National Archives films are mirrored there)."""
    for attempt in range(3):
        try:
            r = requests.get(COMMONS, headers=UA, timeout=40, params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                "gsrsearch": f"{query} filetype:video", "gsrlimit": n, "prop": "imageinfo",
                "iiprop": "url|extmetadata|size|mime"})
            if r.status_code == 200 and '"error"' not in r.text[:300]:
                break
            log(f"commons {r.status_code} for '{query}': {r.text[:160]!r} (retrying)")
        except Exception as e:
            log("commons search failed", query, e)
        time.sleep(10 * (attempt + 1))
    else:
        return []
    found = []
    for p in (r.json().get("query", {}).get("pages", {}) or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata", {})
        lic = clean((md.get("LicenseShortName") or {}).get("value", ""))
        desc = clean((md.get("ImageDescription") or {}).get("value", ""))[:600]
        title = p.get("title", "").replace("File:", "")
        if "video" not in ii.get("mime", "") or not ii.get("url"):
            continue
        if not OK_LICENCE.search(lic) or BAD_LICENCE.search(lic):
            log(f"  skip (licence '{lic}') {title}")
            continue
        if NOT_ORIGINAL.search(title + " " + desc):
            log(f"  skip (someone else's restoration) {title}")
            continue
        found.append({
            "source": "Wikimedia Commons", "title": title, "url": ii["url"], "page": ii.get("descriptionurl"),
            "licence": lic, "width": ii.get("width", 0), "height": ii.get("height", 0),
            "seconds": float(ii.get("duration") or 0), "size": ii.get("size", 0), "description": desc,
            "date": clean((md.get("DateTimeOriginal") or {}).get("value", ""))[:40],
            "author": clean((md.get("Artist") or {}).get("value", ""))[:100],
            "credit": clean((md.get("Credit") or {}).get("value", ""))[:160]})
    return found


ARCHIVE_SOURCE = re.compile(r"(national archives|nara|signal corps|111-adc|library of congress|army pictorial|"
                            r"imperial war museum|bundesarchiv|ushmm|holocaust memorial|navy|marine corps|"
                            r"office of war information|universal newsreel)", re.I)


def film_year(v):
    """The year the film was shot: the archive's date field first (a 2024 ceremony video may say 1944 in its title)."""
    for text in (v.get("date", ""), v["title"]):
        years = [int(y) for y in re.findall(r"\b(18[89]\d|19\d\d|20\d\d)\b", text)]
        if years:
            return max(years) if text is v.get("date", "") else min(years)
    return None


def search(queries, max_videos=4, max_mb=400, era_end=None):
    seen, out = set(), []
    for q in queries:
        for v in commons_videos(q):
            if v["title"] in seen or v["width"] < 400 or (v["size"] or 0) > max_mb * 1e6:
                continue
            if v["seconds"] and v["seconds"] < 8:
                continue
            if v["height"] > v["width"]:  # phone video: never period film
                continue
            yr = film_year(v)
            if era_end and yr and yr > era_end + 5:
                log(f"  skip (modern, {yr}) {v['title']}")
                continue
            blob = " ".join([v["title"], v["description"], v["author"], v["credit"]])
            # free-licence copies uploaded by private people may be someone's re-edit: only archive copies, unless
            # the film itself is marked public domain
            if not ARCHIVE_SOURCE.search(blob) and not re.search(r"public domain|^pd|cc0", v["licence"], re.I):
                log(f"  skip (not an archive copy) {v['title']}")
                continue
            v["archive"] = bool(ARCHIVE_SOURCE.search(blob))
            seen.add(v["title"])
            out.append(v)
        time.sleep(1.5)
    out.sort(key=lambda v: (not v.get("archive"), -(v["width"] * v["height"])))
    return out[:max_videos * 3]


# ------------------------------------------------------------------ video helpers
def probe(path):
    j = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(path)],
                                  capture_output=True, text=True).stdout or "{}")
    st = (j.get("streams") or [{}])[0]
    num, _, den = (st.get("r_frame_rate") or "24/1").partition("/")
    return {"w": st.get("width", 0), "h": st.get("height", 0), "fps": float(num) / float(den or 1),
            "seconds": float((j.get("format") or {}).get("duration") or 0)}


def download(v, folder):
    path = folder / (re.sub(r"[^A-Za-z0-9]+", "_", v["title"])[:70] + Path(v["title"]).suffix.lower())
    if path.exists() and path.stat().st_size > 1000:
        return path
    for attempt in range(3):
        try:
            with requests.get(v["url"], headers=UA, timeout=120, stream=True) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            return path
        except Exception as e:
            log("download failed (retrying)", v["title"], e)
            time.sleep(6 * (attempt + 1))
    return None


def frame_at(path, t, w=480):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1",
                          "-vf", f"scale={w}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                         capture_output=True).stdout
    if not raw:
        return None
    import io
    return Image.open(io.BytesIO(raw)).convert("RGB")


def sheet(tiles, out, cols=4, w=480, h=360, title=""):
    """tiles = [(label, PIL image)] -> one numbered contact sheet."""
    rows = (len(tiles) + cols - 1) // cols
    top = 50 if title else 0
    im = Image.new("RGB", (cols * w, rows * h + top), (12, 12, 12))
    d = ImageDraw.Draw(im)
    try:
        f, fs = ImageFont.truetype(FONT, 26), ImageFont.truetype(FONT, 20)
    except OSError:
        f = fs = ImageFont.load_default()
    if title:
        d.text((12, 12), title[:150], fill=(240, 200, 90), font=fs)
    for i, (label, t) in enumerate(tiles):
        x, y = (i % cols) * w, (i // cols) * h + top
        if t is not None:
            t = t.copy()
            t.thumbnail((w - 6, h - 6))
            im.paste(t, (x + 3, y + 3))
        d.rectangle([x + 3, y + 3, x + 110, y + 38], fill=(0, 0, 0))
        d.text((x + 8, y + 6), str(label), fill=(255, 60, 60), font=f)
    im.save(out, quality=85)
    return out


def brightness_ok(img):
    g = img.convert("L").resize((64, 48))
    px = list(g.getdata())
    mean = sum(px) / len(px)
    spread = (sum((p - mean) ** 2 for p in px) / len(px)) ** 0.5
    return 25 < mean < 235 and spread > 18  # not a black leader, a white flash or a blank card


# ------------------------------------------------------------------ picking the right moments
def pick_moments(path, v, scene, workdir, want=2, seg=6.0):
    """Look at 16 frames across the film and pick the moments that show what the sentence says and are ad-safe.
    Uses the factory's free Gemini checker when it is available, otherwise a simple brightness test."""
    info = probe(path)
    dur = info["seconds"] or v.get("seconds") or 0
    if dur < seg + 2:
        return []
    lo, hi = min(8.0, dur * 0.05), max(dur - seg - 2, 1)
    times = [lo + (hi - lo) * k / 15 for k in range(16)]
    frames = [(f"{k + 1}", frame_at(path, t)) for k, t in enumerate(times)]
    usable = {k for k, (_, im) in enumerate(frames) if im is not None and brightness_ok(im)}
    sheet_path = workdir / f"pick-{scene['id']}-{re.sub(r'[^A-Za-z0-9]+', '_', v['title'])[:40]}.jpg"
    sheet(frames, sheet_path, title=f"{scene['id']}: {scene['words'][:140]}")
    chosen = []
    if os.getenv("GEMINI_API_KEY"):
        try:
            from factory.common import ask
            res = ask(
                "You are a strict film researcher for an advertiser-friendly history documentary. The numbered tiles "
                "are frames from a real archive film. Film description from the archive: "
                f"\"{v.get('description', '')[:400]}\". The narrator says: \"{scene['words'][:600]}\".\n"
                f"The story happens in: {scene.get('era', 'the period the sentence describes')}.\n"
                "First decide: is this GENUINE PERIOD FILM shot at that time (old black-and-white or early colour "
                "film), not a modern video, re-enactment, ceremony, interview or museum? If not, return no picks.\n"
                "Pick up to 4 tiles whose moment would be a good, honest picture for that sentence (same kind of "
                "place, period and event). NEVER pick a tile that shows: dead or badly wounded people, blood; any "
                "swastika or other Nazi symbol in clear view; a title card, text card, clapperboard, film leader, "
                "a blank or very dark frame. Score each 1-10 for how well it fits.\n"
                "Also give the film's real place and date from the archive description as a short on-screen label, "
                'e.g. "AACHEN, GERMANY · OCT 1944" (just the year if the place is unknown, empty if both unknown).\n'
                'Return JSON {"label":"","picks":[{"tile":3,"score":8,"what":"short description of what is shown"}]}',
                images=[sheet_path], kind="check", temperature=0.1, quiet_fail=True, want_json=True)
            v["label"] = (res or {}).get("label", "") or v.get("label", "")
            for p in sorted((res or {}).get("picks", []), key=lambda p: -p.get("score", 0)):
                k = int(p.get("tile", 0)) - 1
                if k in usable and p.get("score", 0) >= 6:
                    chosen.append((times[k], p.get("what", ""), p.get("score", 0)))
        except Exception as e:
            log("  AI check failed, using the simple test", e)
    if not chosen and not os.getenv("GEMINI_API_KEY"):
        chosen = [(times[k], "", 0) for k in sorted(usable)][::4]
    # keep moments apart so two clips never show the same shot
    out = []
    for t, what, sc in chosen:
        if all(abs(t - o[0]) > seg * 1.5 for o in out):
            out.append((max(0.0, t - seg / 2), what, sc))
        if len(out) >= want:
            break
    return out


CROP_16_9 = "crop='min(iw,ih*16/9)':'min(ih,iw*9/16)'"


def black_bars(path, start, seg):
    """Archive HD transfers often put the old 4:3 picture inside black side bars: find the real picture."""
    r = subprocess.run(["ffmpeg", "-ss", f"{start:.2f}", "-i", str(path), "-t", f"{seg:.2f}", "-vf",
                        "cropdetect=limit=40:round=2:reset=0", "-f", "null", "-"], capture_output=True, text=True)
    found = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", r.stderr)
    if not found:
        return ""
    w, h, x, y = map(int, found[-1])
    return f"crop={w}:{h}:{x}:{y}," if w > 200 and h > 150 else ""


def cut_raw(path, start, seg, out):
    """The untouched piece of the original film (black bars removed, cut to 16:9, steadied to 24 frames a second)."""
    bars = black_bars(path, start, seg)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.2f}", "-i", str(path), "-t", f"{seg:.2f}",
                    "-vf", f"yadif=deint=interlaced,{bars}{CROP_16_9},fps=24", "-an", "-c:v", "libx264", "-crf", "12",
                    "-preset", "veryfast", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def find(spec_path, outdir):
    spec = json.loads(Path(spec_path).read_text())
    out = Path(outdir)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    (out / "films").mkdir(exist_ok=True)
    (out / "check").mkdir(exist_ok=True)
    seg = float(spec.get("seconds", 6))
    rows, n = [], 0
    for scene in spec["scenes"]:
        log(f"== {scene['id']}: {scene['words'][:80]}")
        got = 0
        scene.setdefault("era", spec.get("era", ""))
        for v in search(scene["queries"], max_videos=spec.get("films_per_scene", 3), era_end=spec.get("era_end")):
            if got >= scene.get("clips", 2):
                break
            log(f"  film: {v['title']} ({v['licence']}, {v['width']}x{v['height']}, {v['seconds']:.0f}s)")
            path = download(v, out / "films")
            if not path:
                continue
            for start, what, score in pick_moments(path, v, scene, out / "check", want=scene.get("clips", 2) - got,
                                                   seg=seg):
                n += 1
                cid = f"{scene['id']}-c{n:02d}"
                cut_raw(path, start, seg, out / "raw" / f"{cid}.mp4")
                rows.append({"clip": cid, "scene": scene["id"], "start_s": f"{start:.1f}", "seconds": seg,
                             "shows": what, "fit_score": score, "label": v.get("label", ""),
                             "year": film_year(v) or "", "film": v["title"], "page": v["page"],
                             "licence": v["licence"], "date": v["date"], "author": v["author"],
                             "credit": v["credit"], "archive_description": v["description"][:300]})
                got += 1
                log(f"    clip {cid} at {start:.0f}s: {what}")
        if not got:
            log("  no usable real film found for this scene (it will use photos or AI pictures)")
    with open(out / "SOURCES.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["clip"])
        w.writeheader()
        w.writerows(rows)
    log(f"found {len(rows)} clips")
    return rows


# ------------------------------------------------------------------ for a real video
def plan_spec(folder, out_json):
    """The research wing: read the approved script and decide, scene by scene, where real film can honestly show what
    is said (public events, places, the war, daily life of the period), and how to search for it."""
    from factory.common import ask, read_json
    script = read_json(Path(folder) / "script.json")
    lines = "\n".join(f"{sc.get('n', i + 1)} | {len(sc['text'].split()) / 2.6:.0f}s | {sc['text'][:700]}"
                      for i, sc in enumerate(script["scenes"]))
    res = ask(
        f"ERA CARD: {script.get('era_card')}\nYou are the film researcher of a history documentary. Our rule: show REAL "
        "archive film wherever it honestly fits (public events, places, armies, cities, weather, daily life of the "
        "period); private moments nobody filmed stay AI recreations: NEVER plan film for a scene that tells the story's own private moment (e.g. people inside a house, a conversation, a named person's action) — only for background, context, places and big public events. Every real place, city or event the script names is worth a search (e.g. a city in ruins). Real film exists only after about 1895.\n"
        "For every scene below decide if real film could show part of it. If yes, give: the part of the narration it "
        "would show (copy the words), 4-6 SHORT searches (2-3 words each: Commons needs every word to match) for Wikimedia Commons video files (Commons holds many US "
        "National Archives films: US Army Signal Corps films from Europe 1942-45 are titled like '111-adc-2654 Aachen "
        "Germany', so add searches like '111-adc Belgium', '111-adc Aachen'; also 'Universal Newsreel <subject>'; place names and years "
        "help), and how many different 6-second clips it needs (about one per 12 seconds of the scene, max 5).\n"
        'Return JSON {"era":"one line: period and place","era_end":1945,"scenes":[{"scene":2,"film":true,'
        '"words":"","queries":[""],"clips":3}]}\n\nSCENES (scene number | seconds | text):\n' + lines,
        temperature=0.3, kind="check")
    spec = {"seconds": 6, "films_per_scene": 3, "era": res.get("era", ""), "era_end": res.get("era_end"),
            "scenes": [{"id": f"sc{int(x['scene']):02d}", "words": x.get("words") or "", "queries": x["queries"][:6],
                        "clips": max(1, min(5, int(x.get("clips", 2))))}
                       for x in res.get("scenes", []) if x.get("film") and x.get("queries")]}
    Path(out_json).write_text(json.dumps(spec, indent=1))
    log(f"real film planned for {len(spec['scenes'])} of {len(script['scenes'])} scenes")
    return spec


def attach(view, folder):
    """Put our restored real film on the shots of the scenes it belongs to (instead of an AI picture or a still).
    Each clip is used once; name/date/quote cards and the main characters' scenes are left alone."""
    import csv as _csv
    fdir = Path(folder) / "footage"
    src = fdir / "SOURCES.csv"
    if not src.exists():
        return []
    ban_file = Path(folder) / "BANNED.txt"  # reviewer can ban a clip by its id (e.g. sc24-c07)
    banned = set(ban_file.read_text().split()) if ban_file.exists() else set()
    rows = [r for r in _csv.DictReader(open(src)) if (fdir / "clips" / f"{r['clip']}.mp4").exists()
            and r["clip"] not in banned]
    by_scene = {}
    for r in sorted(rows, key=lambda r: -float(r.get("fit_score") or 0)):
        by_scene.setdefault(int(r["scene"].lstrip("sc")), []).append(r)
    credits, used = [], 0
    for sh in view["shots"]:
        free = by_scene.get(int(sh.get("scene", -1)) if str(sh.get("scene", "")).isdigit() else -1)
        if not free or sh["type"] == "card" or sh.get("character"):
            continue
        r = free.pop(0)
        year = (r.get("year") or "").strip()
        label = "ARCHIVE FILM · " + (r.get("label") or year).upper() if (r.get("label") or year) else "ARCHIVE FILM"
        sh.update(type="film", kind="clip", file=f"footage/clips/{r['clip']}.mp4", label=label[:60], credit=None,
                  clip_seconds=float(r.get("seconds") or 6), motion=False)
        sh.pop("same_as", None)
        used += 1
        credits.append({"title": r["film"].rsplit(".", 1)[0], "artist": r.get("author") or "US National Archives",
                        "licence": r.get("licence", ""), "page": r.get("page", ""), "date": r.get("date", "")})
    seen, uniq = set(), []
    for c in credits:  # one credit line per film, not per clip
        if c["title"] not in seen:
            seen.add(c["title"])
            uniq.append(c)
    log(f"real archive film on {used} shots ({len(uniq)} films)")
    return uniq


# ------------------------------------------------------------------ AI upscaling (Real-ESRGAN general x4 v3)
WEIGHTS = {"main": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
           "wdn": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-wdn-x4v3.pth"}


def _model(denoise=0.5):
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class SRVGGNetCompact(nn.Module):  # same layout as Real-ESRGAN's small video model (BSD-3 licence)
        def __init__(self, feat=64, conv=32, up=4):
            super().__init__()
            self.up = up
            body = [nn.Conv2d(3, feat, 3, 1, 1), nn.PReLU(num_parameters=feat)]
            for _ in range(conv):
                body += [nn.Conv2d(feat, feat, 3, 1, 1), nn.PReLU(num_parameters=feat)]
            body += [nn.Conv2d(feat, 3 * up * up, 3, 1, 1)]
            self.body = nn.ModuleList(body)
            self.upsampler = nn.PixelShuffle(up)

        def forward(self, x):
            out = x
            for layer in self.body:
                out = layer(out)
            return self.upsampler(out) + F.interpolate(x, scale_factor=self.up, mode="nearest")

    cache = Path.home() / ".cache" / "realesrgan"
    cache.mkdir(parents=True, exist_ok=True)
    sd = {}
    for name, url in WEIGHTS.items():
        p = cache / url.rsplit("/", 1)[1]
        if not p.exists():
            p.write_bytes(requests.get(url, timeout=120).content)
        sd[name] = torch.load(p, map_location="cpu", weights_only=True)
        sd[name] = sd[name].get("params", sd[name])
    # Real-ESRGAN's "denoise strength": a mix of the normal and the light-denoise model (old film keeps its grain)
    mixed = {k: denoise * sd["main"][k] + (1 - denoise) * sd["wdn"][k] for k in sd["main"]}
    m = SRVGGNetCompact()
    m.load_state_dict(mixed, strict=True)
    m.eval()
    torch.set_num_threads(os.cpu_count() or 2)
    return m


def upscale_clip(src, dst, height=1080, denoise=0.5, model=None):
    """4x AI upscale: the film is first scaled to a quarter of the target size, then Real-ESRGAN builds the detail
    back at full size (1080p by default; 2160 = 4K)."""
    import numpy as np
    import torch
    model = model or _model(denoise)
    oh, ow = height, height * 16 // 9
    iw, ih = ow // 4, oh // 4
    info = probe(src)
    fps = info["fps"] or 24
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(src), "-vf", f"{CROP_16_9},scale={iw}:{ih}:flags=area",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ow}x{oh}",
                            "-r", f"{fps:.3f}", "-i", "-", "-c:v", "libx264", "-crf", "16", "-preset", "veryfast",
                            "-pix_fmt", "yuv420p", str(dst)], stdin=subprocess.PIPE)
    fsize, t0, k = iw * ih * 3, time.time(), 0
    with torch.inference_mode():
        while True:
            buf = dec.stdout.read(fsize)
            if len(buf) < fsize:
                break
            x = torch.from_numpy(np.frombuffer(buf, np.uint8).reshape(ih, iw, 3).copy()).permute(2, 0, 1)[None]
            y = model(x.float() / 255.0).clamp_(0, 1)
            enc.stdin.write((y[0].permute(1, 2, 0) * 255 + 0.5).byte().numpy().tobytes())
            k += 1
    enc.stdin.close()
    enc.wait()
    dec.wait()
    log(f"  {Path(src).name}: {k} frames in {time.time() - t0:.0f}s ({(time.time() - t0) / max(k, 1):.1f}s a frame)")
    return dst


def upscale_part(rawdir, outdir, part, parts, height=1080):
    clips = sorted(Path(rawdir).glob("*.mp4"))
    mine = [c for i, c in enumerate(clips) if i % int(parts) == int(part)]
    Path(outdir).mkdir(parents=True, exist_ok=True)
    if not mine:
        return
    model = _model(float(os.getenv("FOOTAGE_DENOISE", "0.5")))
    for c in mine:
        upscale_clip(c, Path(outdir) / c.name, height=height, model=model)


# ------------------------------------------------------------------ before / after for the owner
def compare(rawdir, updir, outdir):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    tiles = []
    for up in sorted(Path(updir).glob("*.mp4")):
        raw = Path(rawdir) / up.name
        h = probe(up)["h"] or 1080
        w = h * 16 // 9
        lab = (f"drawtext=fontfile={FONT}:fontsize={h // 24}:fontcolor=white:box=1:boxcolor=black@0.6:"
               "boxborderw=10:x={x}:y=20:text='{t}'")
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-i", str(raw), "-i", str(up), "-filter_complex",
            f"[0:v]scale={w}:{h}:flags=bicubic,crop={w // 2}:{h}:0:0,{lab.format(x=20, t='ORIGINAL FILM')}[a];"
            f"[1:v]scale={w}:{h},crop={w // 2}:{h}:{w // 2}:0,{lab.format(x=20, t='OUR AI RESTORATION')}[b];"
            "[a][b]hstack[v]", "-map", "[v]", "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", str(out / f"before-after-{up.name}")], check=True)
        mid = probe(up)["seconds"] / 2
        tiles.append((up.stem + " old", frame_at(raw, mid, 960)))
        tiles.append((up.stem + " new", frame_at(up, mid, 960)))
    if tiles:
        sheet(tiles, out / "before-after-frames.jpg", cols=2, w=960, h=540)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "plan":
        plan_spec(sys.argv[2], sys.argv[3])
    elif cmd == "find":
        find(sys.argv[2], sys.argv[3])
    elif cmd == "upscale":
        upscale_part(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], int(os.getenv("FOOTAGE_HEIGHT", "1080")))
    elif cmd == "compare":
        compare(sys.argv[2], sys.argv[3], sys.argv[4])
