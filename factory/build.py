"""Step 3: build the video from an approved script.

python -m factory.build <video-folder> [full|preview]
  preview = SOP Part G: only the hardest 15 seconds + a 3-voice audition (cheap check before the full build)
  full    = long video + 4 Shorts + 3 thumbnails + titles/description + Proof folder with all checks
"""
import hashlib
import json, re, os
import shutil
import sys
import time

from . import audit, music, package, render, visuals, voice
T_START = __import__('time').time()
from .common import USAGE, VIDEOS, log, read_json, run, setting, write_json


def _hash(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True).encode()).hexdigest()[:12]


def busiest_window(shots, length=15.0, search_until=240.0):
    best, best_t = -1, 0.0
    starts = [s["start"] for s in shots]
    for t in starts:
        if t > search_until:
            break
        n = sum(1 for x in starts if t <= x < t + length)
        if n > best:
            best, best_t = n, t
    return best_t, best_t + length



def _overlap(a, b):
    wa, wb = set(re.findall(r"[a-z']+", a.lower())), set(re.findall(r"[a-z']+", b.lower()))
    return len(wa & wb) / max(1, len(wa | wb))


def _match_shots(items, shots):
    """items: dicts with sentence, words, start, _key -> {key: new shot id}; same sentence, best word overlap, each shot once."""
    out, used = {}, set()
    for it in sorted(items, key=lambda x: x.get("start", 0)):
        cands = [s for s in shots if s.get("sentence") == it.get("sentence") and s["id"] not in used]
        if not cands:
            continue
        best = max(cands, key=lambda s: (_overlap(it.get("words", ""), s.get("words", "")), -abs(s.get("start", 0) - it.get("start", 0))))
        out[it["_key"]] = best["id"]
        used.add(best["id"])
    return out


def _move_pictures(folder, mapping):
    ai = folder / "ai"
    if not ai.exists():
        return
    tmp = folder / "_work" / "ai_move"
    tmp.mkdir(parents=True, exist_ok=True)
    moved = 0
    for old, new in mapping.items():
        for pat in (f"{old}.png", f"clip_{old}.mp4"):
            f = ai / pat
            if f.exists():
                f.rename(tmp / pat.replace(old, new)); moved += 1
    for f in ai.glob("s*.png"):  # pictures whose sentence no longer exists: made again
        f.unlink()
    for f in tmp.iterdir():
        f.rename(ai / f.name)
    log(f"new shot numbers: moved {moved} old pictures to their matching shots")


def _place_hand_pictures(folder, plan):
    """Owner-approved hand-made pictures (Google Flow) live in flow/pics with the words they belong to (flow/pic_map.json).
    They are put on the shot that says those words in the current plan, whatever its number, and locked."""
    mf = folder / "flow" / "pic_map.json"
    if not mf.exists():
        return
    m = read_json(mf)
    ai = folder / "ai"
    ai.mkdir(exist_ok=True)
    pics = [dict(v, _key=k) for k, v in m.items() if k.endswith(".png")]
    clips = [dict(v, _key=k) for k, v in m.items() if k.endswith(".mp4")]
    locked = set()
    for group, fmt in ((pics, "{}.png"), (clips, "clip_{}.mp4")):
        for key, sid in _match_shots(group, plan["shots"]).items():
            shutil.copy(folder / "flow" / "pics" / key, ai / fmt.format(sid))
            locked.add(sid)
    (folder / "LOCKED.txt").write_text("\n".join(sorted(locked)) + "\n")
    log(f"hand-made pictures placed and locked: {len(locked)}")

def main(name, mode="full"):
    folder = VIDEOS / name
    script = read_json(folder / "script.json")
    work = folder / "_work"
    out = folder / ("Preview" if mode == "preview" else "Final Upload")
    for d in (work, out, folder / "Proof"):
        d.mkdir(parents=True, exist_ok=True)
    report = {"video": name, "mode": mode}

    # 1. voice (reused when the script has not changed)
    sh = _hash([(s["text"], s["mood"]) for s in script["scenes"]] + [setting("VOICE"), setting("VOICE_ENGINE"), setting("GEMINI_VOICE"), setting("VOICE_TEMPO", "1.0"), setting("VOICE_STEADY", "1"), setting("VOICE_TARGET_WPM", "150"), setting("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts"), "direction-cut-1"])
    if (work / "voice.wav").exists() and read_json(work / "voice_hash.json") == sh:
        timeline, words = read_json(work / "timeline.json"), read_json(work / "words.json")
    else:
        timeline, words = voice.narrate(script["scenes"], work)
        write_json(work / "voice_hash.json", sh)
    report.update(minutes=round(timeline["duration"] / 60, 1), wpm=timeline["wpm"])

    # 2. shot plan (one picture per sentence, max 5 s)
    plan = read_json(work / "plan.json")
    if not plan or plan.get("voice_hash") != sh:
        old_plan = plan
        sents = visuals.sentences(script, words)
        plan = visuals.plan_shots(script, sents)
        plan["voice_hash"] = sh
        write_json(work / "plan.json", plan)
        if old_plan:  # a new voice gives new shot numbers: move the old pictures to the shots with the same words
            _move_pictures(folder, _match_shots([dict(s, _key=s["id"]) for s in old_plan["shots"]], plan["shots"]))
    _place_hand_pictures(folder, plan)
    if mode == "preview" and setting("PREVIEW_FIRST_SECONDS", ""):  # owner 27 Dec 2026: check the first minute
        window = (0.0, float(setting("PREVIEW_FIRST_SECONDS")))
    else:
        window = busiest_window(plan["shots"]) if mode == "preview" else None
    view = plan if not window else {"characters": plan["characters"],
                                    "shots": [s for s in plan["shots"] if s["end"] > window[0] and s["start"] < window[1]]}

    # 3. archive pictures (free licences only) and AI recreations on Modal (cost-capped)
    remake = folder / "REMAKE.txt"  # owner/reviewer: shot ids whose AI picture must be made again
    done_file = work / "remade.txt"  # a re-made picture is removed only once, not again on every later build
    done = set(done_file.read_text().split()) if done_file.exists() else set()
    if remake.exists():
        for sid in re.findall(r"s\d{3}", remake.read_text()):
            key = f"{sid}:{__import__('hashlib').md5(remake.read_text().encode()).hexdigest()[:8]}"
            if key in done:
                continue
            if (folder / "ai" / f"{sid}.png").exists():
                (folder / "ai" / f"{sid}.png").unlink()
                log(f"{sid}: picture removed to be made again (REMAKE.txt)")
            done.add(key)
        done_file.write_text("\n".join(sorted(done)))
    if os.environ.get("KAGGLE_API_TOKEN") and mode == "full" and setting("PICTURE_ROUTE", "cloudflare") != "cloudflare":
        visuals.kaggle_leftovers(folder)
    from factory import footage  # owner 27 Dec 2026: real archive film first, restored and upscaled by us
    film_credits = footage.attach(view, folder)
    report["archive_film_shots"] = sum(1 for s in view["shots"] if s.get("type") == "film")
    credits = visuals.fetch_archive(view["shots"], folder, visuals.era_end_year(script)) + film_credits
    for s in view["shots"]:  # a picture made by an earlier build is used again (Kaggle time is precious)
        if (folder / "ai" / f"{s['id']}.png").exists():
            if s["type"] == "archive" and s.get("fallback_ai"):
                s.update(type="ai", prompt=s["fallback_ai"])
                s.pop("file", None)
            s["_has_png"] = True
    max_st, max_cl = int(setting("MAX_AI_STILLS", "45")), int(setting("MAX_AI_CLIPS", "12"))
    spec = visuals.build_modal_spec(view, script, max_st, max_cl)
    limit = float(setting("MAX_MODAL_DOLLARS", "4"))
    if setting("PICTURE_ROUTE", "cloudflare") == "cloudflare":
        limit = 1e9  # Cloudflare's free daily allowance, no money spent; the Modal cost cap does not apply
    while visuals.estimate_cost(spec) > limit and (max_cl > 0 or max_st > 10):
        max_cl, max_st = (max_cl - 2, max_st) if max_cl > 0 else (max_cl, max_st - 5)
        for s in view["shots"]:
            s.pop("same_as", None)
        spec = visuals.build_modal_spec(view, script, max_st, max(0, max_cl))
    report["modal_estimate_usd"] = visuals.estimate_cost(spec)
    report["ai_stills"], report["ai_clips"] = len(spec["shots"]), sum(1 for s in spec["shots"] if s.get("motion"))
    modal_ok = True
    if spec["shots"]:
        if read_json(work / "modal_done.json") != _hash(spec):
            try:
                if setting("PICTURE_ROUTE", "cloudflare") == "cloudflare":  # owner 27 Dec 2026: Cloudflare first
                    made, missing, used_up = visuals.run_cloudflare(spec, folder, view)
                    report["cloudflare_pictures"] = made
                    if missing and used_up and mode == "full":
                        # quality first: never build the video with missing pictures; the saved pictures stay
                        report["pictures_missing"] = len(missing)
                        write_json(work / "report_partial.json", report)
                        todo = [{"id": sh["id"], "words": sh.get("words", ""), "prompt": sh.get("prompt", ""),
                                 "refs": sh.get("refs")} for sh in spec["shots"] if sh["id"] in missing]
                        write_json(work / "missing_pictures.json", todo)  # can be made by hand (e.g. Google Flow)
                        for t in todo:
                            log(f"MISSING {t['id']}: {t['prompt'][:300]}")
                        raise SystemExit(f"PICTURES NOT FINISHED: {len(missing)} of {len(spec['shots'])} still to make. "
                                         "Cloudflare's free daily allowance is used up; run the full build again after "
                                         "00:00 UTC (05:30 India time). Pictures made so far are kept.")
                    if missing:
                        log("pictures still missing (they become the nearest story picture):", missing)
                elif os.environ.get("KAGGLE_API_TOKEN"):  # Kaggle (23 Dec 2026); Modal only if it fails
                    try:
                        report["kaggle_pictures"] = visuals.run_kaggle(spec, folder, view)
                    except RuntimeError as ke:
                        log("Kaggle pictures failed, trying Modal:", ke)
                        report["kaggle_error"] = str(ke)[:300]
                        visuals.run_modal(spec, folder)
                else:
                    visuals.run_modal(spec, folder)
                write_json(work / "modal_done.json", _hash(spec))
            except RuntimeError as e:  # e.g. Modal's free monthly credit is used up: real archive pictures instead
                modal_ok = False
                log("AI pictures unavailable, using archive pictures:", e)
                report["ai_pictures"] = "skipped: " + (work / "modal_log.txt").read_text()[-300:].strip()
                visuals.ai_to_archive(view, script, folder, credits)
        if modal_ok:
            visuals.attach_ai(view, folder)

    # 4. picture check; one cheap re-try round for failed AI pictures (stills only)
    flags = visuals.check_pictures(view, folder, script)
    locked_file = folder / "LOCKED.txt"  # hand-made, owner-path pictures (e.g. Google Flow character scenes): never replaced
    locked = set(locked_file.read_text().split()) if locked_file.exists() else set()
    if locked:
        report["locked_flags"] = [f for f in flags if f.get("id") in locked]
        flags = [f for f in flags if f.get("id") not in locked]
    by_id = {s["id"]: s for s in view["shots"]}
    retry = []
    if not modal_ok:  # no AI re-tries possible: replace flagged pictures with new archive searches, then re-check
        report["pictures_replaced"] = visuals.repair_archive(view, folder, script, flags, credits)
        flags = []
    if visuals.CHECK_STATE["incomplete"]:
        report["picture_check"] = f"INCOMPLETE: {visuals.CHECK_STATE['incomplete']} pictures not checked (free AI quota)"
    for f in flags:
        s = by_id.get(f.get("id"))
        if not s:
            continue
        if s["type"] == "archive":
            s.update(type="ai", prompt=s.get("fallback_ai") or s.get("query"), motion=False)
            s.pop("file", None)
        if s["type"] == "ai":
            s["prompt"] = f"{s.get('prompt', '')} (Avoid this problem: {f.get('reason', '')})"
            retry.append(s)
    report["picture_flags"] = len(flags)
    elapsed = (time.time() - T_START) / 60
    if retry and mode == "full" and modal_ok and elapsed < float(setting("RETRY_IF_UNDER_MINUTES", "190")):
        rspec = visuals.build_modal_spec({"characters": plan["characters"], "shots": retry}, script,
                                         int(setting("MAX_RETRY_STILLS", "8")), 0)
        kept = {}
        for k, s in enumerate(rspec["shots"]):
            s["seed"] += 777 + k
            png = folder / "ai" / f"{s['id']}.png"
            if png.exists():  # set the flagged picture aside; it comes back only if no new one is made
                kept[png] = png.with_suffix(".flagged.png")
                png.rename(kept[png])
        try:
            if setting("PICTURE_ROUTE", "cloudflare") == "cloudflare":  # 28 Dec: re-tries used the empty Kaggle quota
                visuals.run_cloudflare(rspec, folder, plan)
            elif os.environ.get("KAGGLE_API_TOKEN"):
                visuals.run_kaggle(rspec, folder, plan, max_minutes=int(setting("RETRY_KAGGLE_MINUTES", "60")))
            else:
                visuals.run_modal(rspec, folder)
        except RuntimeError as e:
            log("re-try of flagged pictures failed:", e)
        for png, old in kept.items():
            if not png.exists() and old.exists():  # 29 Dec: the old picture was deleted here -> 48 repeated pictures
                old.rename(png)
                log(f"no new picture for {png.stem}: the checked-out picture is kept")
            old.unlink(missing_ok=True)
        for s in retry:
            if s.get("file") and not (folder / s["file"]).exists():
                s.pop("file", None)
        visuals.attach_ai({"characters": plan["characters"], "shots": retry}, folder)
    elif retry:
        log(f"no picture re-try ({elapsed:.0f} min used); flagged AI pictures without a file become cards")
        visuals.attach_ai({"characters": plan["characters"], "shots": [s for s in retry if not s.get("file")]}, folder)
    for s in plan["shots"]:  # a picture that could not be made (re-made or refused) never crashes the render
        if s.get("file") and not (folder / s["file"]).exists():
            log(f"{s['id']}: picture {s['file']} missing, the nearest story picture is used instead")
            s.pop("file", None)
            s.pop("same_as", None)
            if s.get("kind") == "clip":
                s.pop("kind", None)
    report["cards_filled"] = visuals.fill_empty_cards(plan, folder)
    write_json(work / "plan_final.json", plan)

    # 5. sound
    music.score(timeline, work / "score.wav")
    music.mix(work / "voice.wav", work / "score.wav", work / "mix.wav")

    # 6. edit
    picture, shots = render.render_video(plan, folder, work, timeline["duration"], only=window)
    report["shots"] = len(shots)
    if window:
        inwin = [s for s in shots if s["end"] >= window[0] and s["start"] <= window[1]]
        t0 = min(s["start"] for s in inwin)
        clip_len = sum(s["end"] - s["start"] for s in inwin)
        run(["ffmpeg", "-v", "error", "-y", "-ss", t0, "-t", clip_len, "-i", work / "mix.wav", work / "mix_win.wav"])
        render.subtitles([w for w in words if t0 <= w["s"] < t0 + clip_len], work / "subs_win.ass", offset=t0)
        render.finish(picture, work / "mix_win.wav", work / "subs_win.ass", out / "PREVIEW_hardest_15s.mp4")
        lines = [s["text"] for s in script["scenes"][:1]]
        voice.audition([" ".join(lines)[:400]], out)
        write_json(out / "report.json", report | {"window": window, "ai_usage": USAGE})
        log("preview ready:", report)
        return report

    render.subtitles(words, work / "subs.ass")
    final = out / f"{name}.mp4"
    render.finish(picture, work / "mix.wav", work / "subs.ass", final)
    shutil.copy(work / "subs.ass", out / "subtitles-karaoke.ass")
    srt = out / "subtitles-english.srt"
    run(["ffmpeg", "-v", "error", "-y", "-i", work / "subs.ass", srt])

    # 7. checks, Shorts, packaging
    audit.sync_audit(picture, shots, words, folder, work)
    shorts = package.pick_shorts(script, timeline, words)
    made = []
    for k, s in enumerate(shorts):
        try:
            made.append(package.make_short(k, s, picture, work / "mix.wav", words, work, out))
        except Exception as e:  # one broken Short must not stop the long video
            log("short failed", k, e)
    package.thumbnails(plan, folder, out, script)
    package.metadata(script, timeline, folder, out, credits, shorts)
    review = audit.risk_review(final, script, (out / "title-description-tags.txt").read_text(), folder, work,
                               timeline["duration"])
    report.update(shorts=len(made), verdict=review.get("verdict"), self_score=review.get("self_score"),
                  archive_pictures=len(credits), ai_usage=USAGE)
    write_json(folder / "Proof" / "report.json", report)
    for f in ("SCRIPT.md", "CLAIMS.csv", "OWNER-NOTES.md"):
        if (folder / f).exists():
            shutil.copy(folder / f, folder / "Proof" / f)
    log("DONE", report)
    return report


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "full"), indent=1))
