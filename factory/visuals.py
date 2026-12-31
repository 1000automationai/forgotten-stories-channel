"""Shot plan (one picture per sentence, max 5 s), archive photos from Wikimedia Commons (free licences only),
AI recreations on Modal (approved Test-2 models) with a hard cost cap, and an AI picture check."""
import json, os
import math
import re
import subprocess
import time
from pathlib import Path

import requests
from PIL import Image

from . import moods
from .common import ROOT, ask, log, read_json, rulebook, setting, write_json

UA = {"User-Agent": "ForgottenStoriesFactory/1.1 (https://github.com/1000automationai/forgotten-stories-channel; educational history channel) python-requests"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
OK_LICENCE = re.compile(r"(public domain|^pd|cc0|cc[- ]by(-sa)?[- ]?\d|cc[- ]by(-sa)?$|no restrictions)", re.I)
BAD_LICENCE = re.compile(r"(nc|nd|non-?commercial|no ?deriv|fair use|copyrighted)", re.I)
H100_PER_SEC = 3.95 / 3600


# ------------------------------------------------------------------ sentences with times
def sentences(script, words):
    """Split every scene into sentences and give each its start/end from the voice's word timings."""
    out = []
    for sc in script["scenes"]:
        sw = [w for w in words if w["scene"] == sc["n"]]
        if not sw:
            continue
        sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", sc["text"].replace("~", "").strip()) if s.strip()]
        total_chars = sum(len(s) for s in sents) or 1
        pos = 0
        for s in sents:
            a = int(len(sw) * pos / total_chars)
            pos += len(s)
            b = max(a + 1, int(len(sw) * pos / total_chars))
            seg = sw[a:min(b, len(sw))] or sw[-1:]
            out.append({"id": len(out), "scene": sc["n"], "mood": sc["mood"], "text": s,
                        "start": seg[0]["s"], "end": seg[-1]["e"]})
    for i in range(len(out) - 1):  # no gaps: each sentence lasts until the next starts
        out[i]["end"] = out[i + 1]["start"]
    return out


# ------------------------------------------------------------------ shot plan
def plan_shots(script, sents):
    era = script.get("era_card")
    famous = script.get("famous_people", [])
    plan = []
    for k in range(0, len(sents), 45):
        batch = sents[k:k + 45]
        listing = "\n".join(
            f"{s['id']} | {s['end'] - s['start']:.1f}s | mood={s['mood']} | {s['text']}" for s in batch)
        res = ask(
            f"ERA CARD: {era}\nFAMOUS PUBLIC FIGURES IN THIS STORY (never show their photo or AI face): {famous}\n\n"
            "For each narration sentence below, choose the visuals shown WHILE it is spoken (SOP Part E): whatever the "
            "sentence names (person, place, object, date, document) must be on screen. Number of visuals = "
            "ceil(seconds / 4.5), at least 1 (in the first 60 seconds of the video use ceil(seconds / 3)).\n"
            "Each visual is ONE of:\n"
            ' - {"type":"archive","query":"3-6 word Wikimedia Commons search for a real historical photo/painting/map/'
            'document of exactly this","fallback_ai":"AI prompt to use if no archive picture exists"}\n'
            ' - {"type":"ai","prompt":"detailed visual description of the scene in the era card\'s period, positively '
            'described clothes/objects (never write no X), people\'s faces/body language matching the mood","motion":'
            'true/false (true only for action or life moments that benefit from a 5-second moving clip),"character":'
            '"name of a recurring ordinary (non-famous) person or empty","object_closeup":true/false}\n'
            ' - {"type":"card","kind":"date|name|quote|text|map","title":"BIG TEXT (max 6 words)","sub":"small text"}\n'
            "Use archive first whenever real photos/paintings could exist (photos only after ~1840). Use cards for dates, "
            "names of key people the first time, documented quotes, and famous people (name card instead of a face). "
            "Vary the visuals; never the same picture twice in a row. Ad-safe: no blood, bodies, gore.\n"
            "Also list recurring ordinary characters with a portrait description (period clothes, age, face).\n"
            'Return JSON {"characters":{"Name":"portrait description"},"shots":[{"sentence":0,"visuals":[{...}]}]}\n\n'
            f"SENTENCES (id | seconds | mood | text):\n{listing}",
            system=rulebook(), temperature=0.5)
        plan.append(res)
        log(f"shot plan for sentences {batch[0]['id']}-{batch[-1]['id']}")
    chars, shots = {}, []
    by_id = {s["id"]: s for s in sents}
    for p in plan:
        chars.update(p.get("characters") or {})
        for item in p.get("shots", []):
            s = by_id.get(item.get("sentence"))
            if not s:
                continue
            vis = item.get("visuals") or [{"type": "card", "kind": "text", "title": s["text"][:40], "sub": ""}]
            need = max(1, math.ceil((s["end"] - s["start"]) / (3.0 if s["start"] < 60 else 4.5)))
            while len(vis) < need:  # not enough pictures: reuse as a different crop
                vis.append(dict(vis[len(vis) % len(vis)], crop=len(vis)))
            dur = (s["end"] - s["start"]) / len(vis)
            for j, v in enumerate(vis):
                shots.append(dict(v, sentence=s["id"], mood=s["mood"], scene=s["scene"], words=s["text"],
                                  start=round(s["start"] + j * dur, 3), end=round(s["start"] + (j + 1) * dur, 3)))
    for i, sh in enumerate(shots):
        sh["id"] = f"s{i:03d}"
    return {"characters": chars, "shots": shots}


# ------------------------------------------------------------------ archive (Wikimedia Commons, Openverse backup)
OPENVERSE = "https://api.openverse.org/v1/images/"
OV_LICENCE = {"cc0": "CC0", "pdm": "Public domain", "by": "CC BY", "by-sa": "CC BY-SA"}


def openverse_search(query, n=6):
    """Backup when Wikimedia's search is busy: Openverse (open-licence image search, includes Wikimedia Commons and
    museum/government collections). Only licences that allow commercial use AND edits (CC0, public domain, BY, BY-SA)."""
    try:
        r = requests.get(OPENVERSE, headers=UA, timeout=40, params={
            "q": query, "license": "cc0,pdm,by,by-sa", "page_size": n, "mature": "false"})
        if r.status_code != 200:
            log(f"openverse {r.status_code} for '{query}'")
            return []
        res = r.json().get("results", [])
    except Exception as e:
        log("openverse failed", query, e)
        return []
    found = []
    for x in res:
        lic = OV_LICENCE.get((x.get("license") or "").lower())
        if not lic or (x.get("width") or 0) < 700 or not x.get("url"):
            continue
        ver = x.get("license_version") or ""
        found.append({"url": x["url"], "page": x.get("foreign_landing_url"), "licence": f"{lic} {ver}".strip(),
                      "artist": (x.get("creator") or "")[:80], "date": "", "title": (x.get("title") or query)[:80]})
    log(f"openverse: {len(found)} for '{query}'")
    return found

def commons_search(query, n=6):
    j = {}
    for attempt in range(3):  # Openverse is the backup, so don't wait long on a busy Commons
        try:
            r = requests.get(COMMONS, headers=UA, timeout=40, params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6, "gsrsearch": query,
                "gsrlimit": n, "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 1920,
                "maxlag": 5})
            if r.status_code == 200 and "error" not in r.text[:200]:
                j = r.json()
                break
            log(f"commons search {r.status_code} for '{query}': {r.text[:200]!r} (retrying)")
        except Exception as e:
            log("commons search failed", query, e)
        time.sleep(min(30, 5 * (attempt + 1)))
    if not j:
        return openverse_search(query, n)
    found = []
    for p in (j.get("query", {}).get("pages", {}) or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata", {})
        lic = (md.get("LicenseShortName", {}) or {}).get("value", "")
        if not ii.get("thumburl") or "image/" not in ii.get("mime", "") or "svg" in ii.get("mime", ""):
            continue
        if not OK_LICENCE.search(lic) or BAD_LICENCE.search(lic) or ii.get("width", 0) < 700:
            continue
        artist = re.sub("<[^>]+>", "", (md.get("Artist", {}) or {}).get("value", "")).strip()[:80]
        date = re.sub("<[^>]+>", "", (md.get("DateTimeOriginal", {}) or {}).get("value", "")).strip()[:30]
        found.append({"url": ii["thumburl"], "page": ii.get("descriptionurl"), "licence": lic, "artist": artist,
                      "date": date, "title": p.get("title", "").replace("File:", "")})
    return found


def _arch_path(adir, pick):
    return adir / (re.sub(r"[^A-Za-z0-9]+", "_", pick["title"])[:60] + ".jpg")


# Claude's own limit: photos of famous public figures are never placed automatically (the owner places them himself)
FAMOUS = re.compile(r"(big three|yalta|potsdam conference|tehran conference|churchill|roosevelt|truman|stalin|hitler|"
                    r"mussolini|eisenhower|patton|montgomery|de gaulle|himmler|goebbels|g[oö]ring|rommel|macarthur|"
                    r"bradley|zhukov|hirohito|tojo|franco|kaiser wilhelm|wilhelm ii|lenin|trotsky|president|"
                    r"prime minister|chancellor|general of the army|field marshal)", re.I)


def fetch_archive(shots, folder, era_end=None, banned=None, used=None):
    """Find a free-licence picture for every archive shot. Pictures that failed a check (banned) are never used
    again, and a picture already used elsewhere is only picked again when the search has nothing new."""
    adir = folder / "archive"
    adir.mkdir(exist_ok=True)
    banned = banned if banned is not None else set()
    ban_file = folder / "BANNED.txt"  # reviewer: archive pictures that must never be used in this video
    if ban_file.exists():
        banned |= {ln.strip() for ln in ban_file.read_text().splitlines() if ln.strip() and not ln.startswith("#")}
    used = used if used is not None else {}
    cache, credits = {}, []
    for sh in shots:
        if sh["type"] != "archive":
            continue
        q = sh.get("query", "")
        if q not in cache:
            cache[q] = commons_search(q)
            time.sleep(1.5)
        cands = [c for c in cache[q] if str(_arch_path(adir, c).relative_to(folder)) not in banned
                 and not FAMOUS.search(" ".join(str(c.get(k) or "") for k in ("title", "description")))]
        if era_end and setting("NO_MODERN_PHOTOS", "0") == "1":  # e.g. a 1950s jet in a 1944 story
            def _yr(c):
                m = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", c.get("date") or c.get("title") or "")
                return int(m.group(1)) if m else None
            cands = [c for c in cands if not (_yr(c) and _yr(c) > era_end + 5)]
        pick = None
        if cands:
            start = sh.get("crop", 0) % len(cands)
            order = cands[start:] + cands[:start]
            fresh = [c for c in order if used.get(str(_arch_path(adir, c).relative_to(folder)), 0) == 0]
            pick = (fresh or sorted(order, key=lambda c: used.get(str(_arch_path(adir, c).relative_to(folder)), 0)))[0]
        if not pick:
            sh.pop("file", None)
            sh.update(type="ai", prompt=sh.get("fallback_ai") or sh.get("query"), motion=False)
            continue
        path = _arch_path(adir, pick)
        if not path.exists():
            try:
                for attempt in range(3):
                    rr = requests.get(pick["url"], headers=UA, timeout=60)
                    if rr.status_code == 200:
                        break
                    log(f"download {rr.status_code} {pick['url'][:90]} (retrying)")
                    time.sleep(4 * (attempt + 1))
                data = rr.content
                Image.open(__import__("io").BytesIO(data)).convert("RGB").save(path, quality=92)
            except Exception as e:
                log("download failed", pick["url"], e)
                sh.pop("file", None)
                sh.update(type="ai", prompt=sh.get("fallback_ai") or q, motion=False)
                continue
            credits.append(pick)
        rel = str(path.relative_to(folder))
        used[rel] = used.get(rel, 0) + 1
        year = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", pick["date"] or pick["title"])
        if year and era_end and int(year.group(1)) > era_end + 5:
            label = f"MODERN PHOTO · {year.group(1)}"  # e.g. a preserved aircraft today: never pass it off as archive
        else:
            label = f"ARCHIVE · {year.group(1)}" if year else "PICTURE"
        sh.update(file=rel, label=label, credit=pick)
    return credits


# ------------------------------------------------------------------ AI recreations on Modal
def era_style(era):
    period = (era or {}).get("period", "")
    place = (era or {}).get("place", "")
    return (f"Cinematic film still from a high-budget historical drama set in {place} during {period}, shot on 35mm "
            "film, natural light, period-accurate clothing, buildings and objects, muted true-to-life colours, subtle "
            "film grain, sharp focus, highly detailed faces with natural skin. Not CGI, not a cartoon. No text, no "
            "letters, no watermark.")


def build_modal_spec(plan, script, max_stills, max_clips):
    ai = [s for s in plan["shots"] if s["type"] == "ai"]
    uniq, keep = {}, []
    for s in ai:  # identical prompts share one picture (different crop)
        key = (s.get("prompt") or "")[:200]
        if key in uniq:
            s["same_as"] = uniq[key]
        else:
            uniq[key] = s["id"]
            keep.append(s)
    if len(keep) > max_stills:  # over budget: extra shots reuse the nearest picture as a crop
        have = [k["id"] for k in keep if k.get("_has_png")]  # a picture that already exists is always used
        # (30 Dec: capping this list at the budget made 22 later shots all reuse one picture)
        idx = {k["id"]: i for i, k in enumerate(keep)}
        chosen = set(have)
        rest = [k["id"] for k in keep if k["id"] not in chosen]
        for _ in range(max(0, max_stills - len(chosen))):  # fill the biggest gaps first (e.g. a long ending)
            if not rest:
                break
            best = max(rest, key=lambda r: min([abs(idx[r] - idx[c]) for c in chosen] or [999]))
            chosen.add(best)
            rest.remove(best)
        last = None
        for s in ai:
            if s["id"] in chosen:
                last = s["id"]
            elif "same_as" not in s:
                s["same_as"] = last or next(iter(chosen))
                s["crop"] = s.get("crop", 0) + 1
        keep = [s for s in keep if s["id"] in chosen]
    motion = [s for s in keep if s.get("motion")]
    motion = motion[:max_clips]
    names = set(plan["characters"])
    style = era_style(script.get("era_card"))
    spec = {"characters": {}, "shots": []}
    for i, (n, desc) in enumerate(plan["characters"].items()):
        if any(s.get("character") == n for s in keep):
            spec["characters"][re.sub(r"\W+", "_", n)] = {
                "prompt": f"Head and shoulders portrait, plain background. {desc}. {style}", "seed": 500 + i}
    for k, s in enumerate(keep):
        mood_look = moods.look(s["mood"])
        prompt = f"{s.get('prompt', '')} Mood and lighting: {mood_look}."
        if s.get("object_closeup"):
            prompt += " Close-up of the object only, empty of people."
        ch = re.sub(r"\W+", "_", s.get("character") or "")
        spec["shots"].append({
            "id": s["id"], "prompt": prompt, "seed": 9000 + k, "style": style,
            "refs": [ch] if ch and ch in spec["characters"] and s.get("character") in names else [],
            **({"motion": f"Subtle realistic movement: {s.get('prompt', '')[:300]}, {moods.camera(s['mood'])} "
                          "cinematic camera move."} if s in motion else {})})
    return spec


def estimate_cost(spec):
    n_st = len(spec["shots"]) + len(spec["characters"])
    n_cl = sum(1 for s in spec["shots"] if s.get("motion"))
    secs = 240 + n_st * 7 + (n_cl * 80 + min(4, n_cl) * 300 if n_cl else 0)
    return round(secs * H100_PER_SEC, 2)


def run_modal(spec, folder):
    sp = folder / "_work" / "modal_spec.json"
    sp.write_text(json.dumps(spec, indent=1))
    out = folder / "ai"
    out.mkdir(exist_ok=True)
    t = time.time()
    p = subprocess.run(["modal", "run", str(ROOT / "factory" / "modal_gen.py"), "--spec", str(sp), "--out-dir", str(out)],
                       capture_output=True, text=True)
    (folder / "_work" / "modal_log.txt").write_text(p.stdout[-20000:] + "\n" + p.stderr[-20000:])
    if p.returncode != 0:
        log(p.stderr[-3000:])
        raise RuntimeError("Modal picture step failed (see _work/modal_log.txt)")
    log(f"Modal finished in {(time.time() - t) / 60:.1f} min")
    return out


def young_look(desc):
    """'German boy aged 12 ..., later seen as an elderly gentleman with spectacles' put an old man into 1944 scenes.
    Only the look at the time of the story is used."""
    return re.split(r",?\s*\b(?:later|in later life|as an adult|decades later|in old age)\b", desc, 1, flags=re.I)[0].strip(" ,.")


def run_cloudflare(spec, folder, plan=None):
    """Main free picture route since 27 Dec 2026: our Cloudflare Worker fs-pictures (FLUX.2 klein 4B, full size,
    ~5 s a picture, ~60 a day free). Pictures already made are kept. Returns (made_now, missing, allowance_used_up)."""
    from . import cf_pictures
    descs = (plan or {}).get("characters", {})
    by_key = {re.sub(r"\W+", "_", n): young_look(d) for n, d in descs.items()}
    ai = folder / "ai"
    ai.mkdir(exist_ok=True)
    made, missing, used_up, hf_dead, hf_made = 0, [], False, False, 0
    for sh in spec["shots"]:
        png = ai / f"{sh['id']}.png"
        if png.exists():
            continue
        if used_up and (hf_dead or not os.environ.get("HF_TOKEN")):
            missing.append(sh["id"])
            continue
        prompt = re.sub(r"\s*\(Avoid this problem:[^)]*\)", "", sh["prompt"])
        for r in sh.get("refs") or []:
            if r in by_key:
                prompt += f" The person looks like this: {by_key[r]}."
        prompt += " Only the people described are in the picture. " + sh.get("style", "")
        # review 27 Dec 2026: soldiers came out as old men and snow had red stains — describe what we want instead
        if re.search(r"soldier|infantry|troops|\bmen\b|\bgi\b", prompt, re.I) and not re.search(r"\b(old|elderly|aged|later)\b", sh["prompt"], re.I):
            prompt += " " + setting("SOLDIER_AGE", "The soldiers are young men aged eighteen to twenty-two, with smooth young faces.")
        if re.search(r"snow", prompt, re.I):
            prompt += " The snow is clean and pure white."
        if used_up:  # owner 28 Dec: finish with a free back-up route instead of waiting a day
            try:
                cf_pictures.make_hf(prompt, png, sh.get("seed"), int(setting("AI_WIDTH", "1664")),
                                    int(setting("AI_HEIGHT", "928")))
                made += 1
                hf_made += 1
            except RuntimeError as e:
                log(f"{sh['id']}: back-up picture failed: {str(e)[:200]}")
                hf_dead = "402" in str(e) or "credit" in str(e).lower() or hf_made == 0
                missing.append(sh["id"])
            continue
        try:
            cf_pictures.make(prompt, png, sh.get("seed"), setting("CF_MODEL", "") or None,
                             int(setting("AI_WIDTH", "1664")), int(setting("AI_HEIGHT", "928")))
            made += 1
        except RuntimeError as e:
            msg = str(e)
            if "4006" in msg or "daily" in msg.lower() or "neuron" in msg.lower():
                used_up = True
                log("Cloudflare free allowance used up for today:", msg[:200])
                if os.environ.get("HF_TOKEN"):  # try this same picture on the back-up route right away
                    try:
                        cf_pictures.make_hf(prompt, png, sh.get("seed"), int(setting("AI_WIDTH", "1664")),
                                            int(setting("AI_HEIGHT", "928")))
                        made += 1
                        hf_made += 1
                        continue
                    except RuntimeError as e2:
                        log(f"{sh['id']}: back-up picture failed: {str(e2)[:200]}")
                        hf_dead = True
            else:
                log(f"{sh['id']}: picture failed: {msg[:200]}")
            missing.append(sh["id"])
    log(f"Cloudflare: {made} new pictures ({hf_made} from the back-up route), {len(missing)} still missing")
    return made, missing, used_up and bool(missing)


def _kaggle(*args):
    p = subprocess.run(["kaggle", "kernels", *args], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def _kaggle_collect(job, folder):
    user = os.environ.get("KAGGLE_USERNAME", "automationai1000")
    import shutil
    kout = folder / "_work" / f"kout-{job}"
    shutil.rmtree(kout, ignore_errors=True)
    _kaggle("output", f"{user}/{job}", "-p", str(kout))
    ai = folder / "ai"
    ai.mkdir(exist_ok=True)
    n = 0
    for png in kout.rglob("*.png"):
        shutil.copy(png, ai / png.name)
        n += 1
    lt = next(iter(kout.rglob("log.txt")), None)
    if lt:
        log(f"{job} log tail:", lt.read_text()[-600:])
    return n


def _kaggle_state(job):
    user = os.environ.get("KAGGLE_USERNAME", "automationai1000")
    st = _kaggle("status", f"{user}/{job}")[1].lower()
    if "running" in st or "queued" in st:
        return "running"
    return "done" if ("complete" in st or "error" in st or "cancel" in st) else "unknown"


def kaggle_leftovers(folder, wait_minutes=20):
    """Pictures from a Kaggle job that an earlier (stopped) build sent are collected, not made again."""
    if setting("KAGGLE_SKIP", "0") == "1":
        return
    t = time.time()
    names = [f"{setting('KAGGLE_JOB', 'fs-pictures')}-{k + 1}" for k in range(int(setting("KAGGLE_PARALLEL", "2")))]
    for job in names:
        while _kaggle_state(job) == "running" and time.time() - t < wait_minutes * 60:
            log(f"{job} from an earlier build is still making pictures: waiting")
            time.sleep(90)
        log(f"collected {_kaggle_collect(job, folder)} pictures from {job}")


def run_kaggle(spec, folder, plan=None, max_minutes=None):
    """Free AI pictures on Kaggle T4 GPUs (no laptop): full size 1664x928, 4-bit Z-Image in bf16 (8-bit runs out of
    memory, fp16 makes noise), ~6.5 min a picture. Work goes in chunks to whichever of our 2 job slots is free, so it
    keeps moving when other channels hold a Kaggle GPU. Finished pictures are kept between builds."""
    import base64, shutil
    user = os.environ.get("KAGGLE_USERNAME", "automationai1000")
    base = setting("KAGGLE_JOB", "fs-pictures")
    names = [f"{base}-{k + 1}" for k in range(int(setting("KAGGLE_PARALLEL", "2")))]
    max_minutes = max_minutes or int(setting("KAGGLE_MAX_MINUTES", "200"))
    chunk = int(setting("KAGGLE_CHUNK", "8"))
    descs = (plan or {}).get("characters", {})
    by_key = {re.sub(r"\W+", "_", n): young_look(d) for n, d in descs.items()}
    shots = []
    for sh in spec["shots"]:
        # "(Avoid this problem: ... eyeglasses ...)" inside a prompt makes the model draw exactly that
        prompt = re.sub(r"\s*\(Avoid this problem:[^)]*\)", "", sh["prompt"])
        for r in sh.get("refs") or []:
            if r in by_key:
                prompt += f" The person looks like this: {by_key[r]}."
        prompt += " Only the people described are in the picture."
        shots.append({"id": sh["id"], "seed": sh["seed"], "prompt": prompt, "style": sh.get("style", "")})
    work, ai = folder / "_work", folder / "ai"
    ai.mkdir(exist_ok=True)
    todo = [s for s in shots if not (ai / f"{s['id']}.png").exists()]
    log(f"Kaggle: {len(shots) - len(todo)} pictures already made, {len(todo)} to make")
    if setting("KAGGLE_SKIP", "0") == "1":  # deadline mode: use the pictures we have, the rest become cards
        log("KAGGLE_SKIP=1: no new pictures this run")
        if len(shots) - len(todo) == 0:
            raise RuntimeError("no pictures and Kaggle skipped")
        return len(shots) - len(todo)
    queue = [todo[i:i + chunk] for i in range(0, len(todo), chunk)]
    active, t = {}, time.time()
    while (queue or active) and time.time() - t < max_minutes * 60:
        for job in [j for j in names if j not in active]:
            if not queue:
                break
            part = queue[0]
            ksp = {"width": int(setting("AI_WIDTH", "1664")), "height": int(setting("AI_HEIGHT", "928")),
                   "z_8bit": False, "dtype": "bf16", "characters": {}, "shots": part}
            kjob = work / f"kjob-{job}"
            shutil.rmtree(kjob, ignore_errors=True)
            kjob.mkdir(parents=True)
            code = (ROOT / "factory" / "kaggle_gen.py").read_text()
            (kjob / "kaggle_gen.py").write_text(code.replace("__SPEC_B64__", base64.b64encode(json.dumps(ksp).encode()).decode()))
            (kjob / "kernel-metadata.json").write_text(json.dumps({
                "id": f"{user}/{job}", "title": job, "code_file": "kaggle_gen.py", "language": "python",
                "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
                "machine_shape": "NvidiaTeslaT4", "dataset_sources": [], "competition_sources": [], "kernel_sources": []}))
            rc, out = _kaggle("push", "-p", str(kjob))
            if "session count" in out:
                break  # no free GPU right now; try again in a minute
            if rc != 0 or "error" in out.lower():
                log(f"Kaggle push failed for {job}: {out[-300:]}")
                break
            active[job] = part
            queue.pop(0)
            log(f"Kaggle job {job} sent: {len(part)} pictures ({len(queue)} chunks waiting)")
        time.sleep(60)
        for job in list(active):
            if _kaggle_state(job) == "done":
                n = _kaggle_collect(job, folder)
                log(f"Kaggle {job} finished: {n} pictures, {(time.time() - t) / 60:.0f} min so far")
                missing = [s for s in active.pop(job) if not (ai / f"{s['id']}.png").exists()]
                if missing and time.time() - t < (max_minutes - 30) * 60:
                    queue.append(missing)  # one more go for pictures that failed
    have = sum(1 for s in shots if (ai / f"{s['id']}.png").exists())
    log(f"Kaggle: {have}/{len(shots)} pictures ready after {(time.time() - t) / 60:.0f} min")
    if have == 0:
        raise RuntimeError("Kaggle made no pictures")
    return have


def attach_ai(plan, folder):
    ai_dir = folder / "ai"
    by_id = {s["id"]: s for s in plan["shots"]}
    for s in plan["shots"]:
        if s["type"] != "ai":
            continue
        src = s.get("same_as") or s["id"]
        clip, still = ai_dir / f"clip_{src}.mp4", ai_dir / f"{src}.png"
        if clip.exists() and src == s["id"]:
            s["file"], s["kind"] = str(clip.relative_to(folder)), "clip"
        elif still.exists():
            s["file"], s["kind"] = str(still.relative_to(folder)), "image"
        s["label"] = "AI RECREATION"
        if "file" not in s:  # picture failed: fall back to a text card so the line still has a visual
            s.update(type="card", kind="text", title=_card_title(s), sub="")
        by_id[s["id"]] = s


# ------------------------------------------------------------------ picture check (free Gemini vision)
def contact_sheet(items, folder, path, cols=4, w=480, h=270):
    from PIL import ImageDraw, ImageFont
    rows = math.ceil(len(items) / cols)
    sheet = Image.new("RGB", (cols * w, rows * (h + 70)), "white")
    d = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for k, (label, img_path, text) in enumerate(items):
        x, y = (k % cols) * w, (k // cols) * (h + 70)
        try:
            im = Image.open(folder / img_path).convert("RGB")
            im.thumbnail((w - 6, h - 6))
            sheet.paste(im, (x + 3, y + 3))
        except Exception:
            d.rectangle([x + 3, y + 3, x + w - 3, y + h - 3], fill="grey")
        d.text((x + 4, y + h + 2), label, fill="red", font=font)
        for li, line in enumerate(re.findall(".{1,70}(?:\\s|$)", text)[:4]):
            d.text((x + 4, y + h + 14 + li * 12), line.strip(), fill="black", font=font)
    sheet.save(path, quality=85)
    return path


def check_pictures(plan, folder, script, only=None, tag=""):
    """Every picture is checked against its sentence, the era card and ad-safety, 6 at a time so small details
    (a swastika on a tail fin, a book page, a surgery photo in an air-battle scene) are visible to the checker.
    Returns flags with a better search for archive pictures."""
    seen, items = set(), []
    for s in plan["shots"]:
        if not s.get("file") or s.get("kind") == "clip" or s.get("same_as"):
            continue
        if only is not None and s["id"] not in only:
            continue
        key = (s["file"], s["words"][:80])
        if key not in seen:
            seen.add(key)
            items.append(s)
    bad = []
    proof = folder / "Proof"
    proof.mkdir(exist_ok=True)
    cpath = folder / "_work" / "check_cache.json"
    cache = read_json(cpath) or {}
    def ckey(g):  # a re-made picture has the same name but a new size, so it is checked again
        f = folder / g["file"]
        return "v2|" + g["file"] + f"|{f.stat().st_size if f.exists() else 0}|" + g["words"][:120]  # v2: new rules
    for g in items:  # pictures already judged in an earlier run are not sent to the free AI again
        if ckey(g) in cache and cache[ckey(g)]:
            bad.append(dict(cache[ckey(g)], id=g["id"]))
    items = [g for g in items if ckey(g) not in cache]
    for k in range(0, len(items), 6):
        group = items[k:k + 6]
        sheet = contact_sheet([(g["id"], g["file"], g["words"]) for g in group], folder,
                              proof / f"picture-check{tag}-{k // 6 + 1:02d}.jpg", cols=3, w=640, h=360)
        res = ask(
            f"ERA CARD: {script.get('era_card')}\nYou are a strict picture editor for a history documentary that must "
            "stay advertiser-friendly. Each tile shows a picture (id in red) and the sentence spoken while it is on "
            "screen. Flag a tile if ANY of these is true:\n"
            "1. Wrong subject: a viewer would not connect the picture with the sentence (e.g. a surgery, a crest, a "
            "map or a man at a desk when the sentence is about planes in the air). A related picture of the same "
            "aircraft type, place, unit or period is fine.\n"
            "2. Any swastika, SS runes or other Nazi/extremist symbol ANYWHERE, even small: tail fins, flags, "
            "armbands, cap badges, medals, posters.\n"
            "3. Blood, bodies, wounds or gore.\n"
            "4. Mostly a blank page, a page of printed text, a book cover, a logo or crest, or so dark/blurry that "
            "nothing can be seen.\n"
            "5. Breaks the era (modern objects or clothes) in a way the sentence would mislead about, or is broken/"
            "distorted (AI pictures: melted faces, extra limbs, readable text).\n"
            "6. Wrong place: the sentence happens inside (a room, a cabin, at a table, in bed) but the picture is "
            "outdoors, or the other way round; or the picture is split into two panels.\n"
            "Being an AI recreation is NOT a problem by itself (they are allowed and labelled): never flag a picture "
            "only for looking AI-made, cinematic, clean, staged or modern in style; flag rule 5 only for clearly "
            "visible defects.\n"
            "For each flag give the reason and a 2-5 word Wikimedia Commons search that would find a better REAL "
            "picture for that sentence (never a famous person's face).\n"
            'Return JSON {"flags":[{"id":"s001","reason":"","better_query":""}]}',
            images=[sheet], kind="check", temperature=0.1, quiet_fail=True)
        if res is None:  # free AI quota used up: stop checking, the build says so in its report
            CHECK_STATE["incomplete"] += len(items) - k
            log(f"picture check stopped: free AI quota used up ({len(items) - k} pictures unchecked)")
            break
        ids = {g["id"] for g in group}
        raw = res if isinstance(res, list) else (res.get("flags", []) if isinstance(res, dict) else [])
        got = {f["id"]: f for f in raw if isinstance(f, dict) and f.get("id") in ids}
        bad += list(got.values())
        for g in group:
            f = got.get(g["id"])
            cache[ckey(g)] = {"reason": f.get("reason", ""), "better_query": f.get("better_query", "")} if f else {}
        write_json(cpath, cache)
    return bad


CHECK_STATE = {"incomplete": 0}


def repair_archive(plan, folder, script, flags, credits, rounds=2):
    """No AI pictures possible: flagged pictures are banned and replaced by a new search, then checked again.
    Whatever still fails becomes a text card (a clear card is better than a wrong or unsafe picture)."""
    by_id = {s["id"]: s for s in plan["shots"]}
    banned, replaced = set(), 0
    for rnd in range(rounds + 1):
        todo = []
        for f in flags:
            s = by_id.get(f.get("id"))
            if not s or not s.get("file"):
                continue
            bad_file = s["file"]
            banned.add(bad_file)
            # every shot showing this file inherits the problem when the reason is about the picture itself
            for t in plan["shots"]:
                if t.get("file") == bad_file and t not in todo:
                    todo.append(t)
            s["query"] = (f.get("better_query") or s.get("query") or s["words"][:60]).strip()
        if not todo:
            break
        replaced += len(todo)
        for t in todo:
            t.pop("file", None)
            t.pop("same_as", None)
            if rnd == rounds:
                t.update(type="card", kind="text", title=_card_title(t), sub="")
                continue
            t.update(type="archive", crop=t.get("crop", 0) + 1)
        if rnd == rounds:
            break
        used = {}
        for t in plan["shots"]:
            if t.get("file"):
                used[t["file"]] = used.get(t["file"], 0) + 1
        credits += fetch_archive(todo, folder, era_end_year(script), banned=banned, used=used)
        for t in todo:
            if not t.get("file"):
                t.update(type="card", kind="text", title=_card_title(t), sub="")
        flags = check_pictures(plan, folder, script, only={t["id"] for t in todo if t.get("file")}, tag=f"-fix{rnd + 1}")
        log(f"picture repair round {rnd + 1}: {len(todo)} replaced, {len(flags)} still flagged")
    return replaced


def fill_empty_cards(plan, folder):
    """A line whose picture failed must not become a black text card (they pile up when Commons is busy):
    it shows the nearest real picture of the story instead, with a different crop. Planned cards (chapter,
    'where / when', subscribe) have a subtitle and stay."""
    shots = plan["shots"]
    good = [i for i, x in enumerate(shots) if x.get("file") and (folder / x["file"]).exists() and x.get("kind") != "text"]
    if not good:
        return 0
    n, last_card = 0, -999.0
    gap = float(setting("MIN_SECONDS_BETWEEN_CARDS", "30"))
    for x in sorted(shots, key=lambda q: q["start"]):  # planned cards too close together become pictures
        if x.get("type") == "card" and x.get("sub"):
            if x["start"] - last_card < gap:
                x["sub"] = ""
                x["kind"] = "text"
            else:
                last_card = x["start"]
    for i, x in enumerate(shots):
        if x.get("type") == "card" and x.get("kind") == "text" and not x.get("sub"):
            prev = shots[i - 1].get("file") if i else None
            near = sorted(good, key=lambda j: abs(j - i))
            pick = next((j for j in near if shots[j]["file"] != prev), near[0])
            src = shots[pick]
            x.update(type=src["type"], kind=src.get("kind", "image"), file=src["file"], label=src.get("label", ""),
                     crop=src.get("crop", 0) + 1 + (n % 3))
            if src.get("credit"):
                x["credit"] = src["credit"]
            x.pop("title", None)
            n += 1
    log(f"{n} empty text cards now show the nearest story picture")
    return n


def _card_title(s):
    w = re.sub(r"[^\w' -]", "", s["words"]).split()
    return " ".join(w[:6]).upper()


# ------------------------------------------------------------------ no Modal credit: archive pictures instead
def era_end_year(script):
    """Last year of the story's period (from the era card), used to label later photos as MODERN PHOTO."""
    ys = [int(y) for y in re.findall(r"\b(1[0-9]\d\d|20\d\d)\b", str((script.get("era_card") or {}).get("period", "")))]
    return max(ys) if ys else None


def ai_to_archive(plan, script, folder, credits):
    """Used when Modal can't make AI pictures (e.g. the free monthly credit is used up).
    Every AI shot becomes a real archive picture (Wikimedia Commons, free licences only). Shots with no match reuse
    the nearest archive picture as a different crop, so every line still has a moving picture; text cards are the
    last resort."""
    ai = [s for s in plan["shots"] if s["type"] == "ai"]
    if not ai:
        return 0
    era = script.get("era_card")
    qpath = folder / "_work" / "queries.json"
    queries = read_json(qpath) or {}
    todo = [s for s in ai if s["id"] not in queries]
    for k in range(0, len(todo), 60):
        batch = todo[k:k + 60]
        listing = "\n".join(f"{s['id']} | {s['words'][:160]} | {str(s.get('prompt', ''))[:200]}" for s in batch)
        res = ask(
            f"ERA CARD: {era}\nThere is no budget for AI pictures in this video. For each shot below (id | sentence "
            "spoken | the picture we wanted), give a 2-5 word Wikimedia Commons search that will find a REAL "
            "historical photo, painting, map or document showing the same thing or the closest real equivalent "
            "(e.g. the aircraft type, the place, the unit, a period photo of the same kind of scene). Never search for "
            "photos of a specific famous person's face. Ad-safe: no bodies or gore.\n"
            'Return JSON {"q":{"s001":"B-17 Flying Fortress formation", ...}}\n\n' + listing,
            kind="check", temperature=0.2, quiet_fail=True) or {}
        queries.update(res.get("q") or {})
        write_json(qpath, queries)
    for s in ai:
        s.update(type="archive", query=queries.get(s["id"]) or s["words"][:60], fallback_ai="")
        s.pop("same_as", None)
        s.pop("motion", None)
    credits += fetch_archive(ai, folder, era_end_year(script))
    # anything still without a picture: reuse the nearest real picture as a new crop
    real = [s for s in plan["shots"] if s.get("file") and s["type"] == "archive"]
    last = real[0] if real else None
    missing = 0
    for s in plan["shots"]:
        if s.get("file") and s["type"] == "archive":
            last = s
            continue
        if s["type"] == "ai" and not s.get("file"):
            missing += 1
            if last and missing % 2:  # at most every other gap reuses a nearby picture; the rest are cards
                s.update(type="archive", file=last["file"], label=last.get("label", "ARCHIVE"),
                         credit=last.get("credit"), crop=last.get("crop", 0) + 1 + missing % 3)
            else:
                s.update(type="card", kind="text", title=_card_title(s), sub="")
    log(f"no AI pictures: {len(ai)} shots switched to archive pictures, {missing} reuse a nearby picture")
    return len(ai)
