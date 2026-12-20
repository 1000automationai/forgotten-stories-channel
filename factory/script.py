"""Step 2: research -> claim ledger -> script (written for a 15-year-old) -> checks -> audio-only test.

Usage: python -m factory.script "topic or idea title" ["optional angle / owner notes"]
Output: videos/<date>-<slug>/ with script.json, SCRIPT.md, CLAIMS.csv, OWNER-NOTES.md (+ audio test in the Release)
"""
import csv
import datetime as dt
import os
import re
import sys

import requests

from . import moods
from .common import VIDEOS, ask, log, read_json, rulebook, setting, slugify, write_json, USAGE

UA = {"User-Agent": "ForgottenStoriesFactory/1.0 (educational history channel)"}
WIKI = "https://en.wikipedia.org/w/api.php"


# ------------------------------------------------------------------ research
def wiki_sources(topic, pages=3, cap=45000):
    """Wikipedia is only used to FIND sources (Tier 3): we pass its wikitext so the cited books/archives come along."""
    hits = requests.get(WIKI, headers=UA, timeout=30, params={
        "action": "query", "list": "search", "srsearch": topic, "srlimit": pages, "format": "json"}).json()
    texts = []
    for h in hits.get("query", {}).get("search", []):
        j = requests.get(WIKI, headers=UA, timeout=60, params={
            "action": "parse", "page": h["title"], "prop": "wikitext", "format": "json", "redirects": 1}).json()
        wt = j.get("parse", {}).get("wikitext", {}).get("*", "")
        texts.append(f"=== WIKIPEDIA ARTICLE: {h['title']} ===\n{wt[:cap]}")
        log("research page:", h["title"], len(wt), "chars")
    return texts


def build_ledger(topic, angle, research):
    res = ask(
        f"TOPIC: {topic}\nOWNER'S ANGLE/NOTES: {angle or '(none)'}\n\n"
        "From the research below, build the CLAIM LEDGER for a 15–18 minute documentary. Include every fact the "
        "story could use: dates, numbers, names, places, quotes, causes, and every first/only/largest claim, plus "
        "human details. For EACH claim give the underlying source(s) cited in the article's <ref> tags (author, "
        "title, publisher, year, page/URL) — never cite Wikipedia itself. Tier 1 = academic books, journals, "
        "primary documents, archives, contemporary newspapers; Tier 2 = museums, Britannica, newspapers of record, "
        "history magazines. Status: Confirmed (2 independent Tier 1/2 or 1 primary), Likely (1 source), Disputed "
        "(sources disagree), Belief (tradition/legend), Unverified (no proper source -> will be cut).\n"
        "Also give an era_card and the 5 most likely existing big YouTube angles on this topic, plus OUR different angle.\n"
        'Return JSON {"claims":[{"id":"C1","claim":"","source_1":"","source_2":"","tier":1,"status":"Confirmed"}],'
        '"era_card":{"period":"","place":"","season":"","social_class":"","technology":""},'
        '"big_video_angles":["..."],"our_angle":"","famous_people_in_story":["names of famous public figures"]}\n\n'
        "RESEARCH:\n" + "\n\n".join(research), system=rulebook(), temperature=0.2, max_tokens=24000)
    res["claims"] = [c for c in res.get("claims", []) if c.get("status") != "Unverified"]
    return res


# ------------------------------------------------------------------ writing
def plan_story(topic, ledger, notes):
    target = int(setting("TARGET_WORDS", "2600"))
    return ask(
        f"TOPIC: {topic}\nOUR ANGLE: {ledger.get('our_angle')}\nOWNER NOTES: {notes or '(none)'}\n"
        f"ERA CARD: {ledger.get('era_card')}\n\nCLAIMS (use only these):\n{ledger['claims']}\n\n"
        f"Plan the story. Choose the shape that suits THIS story (not a template). About {target} words total if the "
        "claims support it (fewer if the story is thin — never pad). Split into 20–28 scenes of 80–130 words. For each "
        f"scene: the beat (what happens), the claim ids it uses, and ONE mood from {moods.NAMES}. Moods must flow "
        "(a mood lasts 2+ scenes except grief/danger/wonder). Mark where the subscribe ask (3–6 min) and the comment "
        "prompt go. Give 5 title options (rulebook patterns) and the opening question.\n"
        'Return JSON {"shape":"","opening_question":"","title_options":[""],"scenes":[{"n":1,"beat":"","claims":["C1"],'
        '"mood":"curious","note":"subscribe ask|comment prompt|"}]}', system=rulebook(), temperature=0.8)


def write_scenes(topic, ledger, plan, cache=None):
    written = (read_json(cache / "scenes.json") if cache else None) or []
    scenes = plan["scenes"]
    for first in range(0, len(scenes), 6):
        if first < len(written):
            continue
        batch = scenes[first:first + 6]
        so_far = " ".join(s["text"] for s in written)[-6000:]
        res = ask(
            f"TOPIC: {topic}\nSTORY SHAPE: {plan.get('shape')}\nOPENING QUESTION: {plan.get('opening_question')}\n"
            f"ERA CARD: {ledger.get('era_card')}\nCLAIMS:\n{ledger['claims']}\n\nFULL PLAN:\n{scenes}\n\n"
            f"STORY SO FAR (end):\n{so_far or '(this is the start)'}\n\n"
            f"Write the narration for scenes {batch[0]['n']}–{batch[-1]['n']} only. Follow every storytelling rule: "
            "simple words a 15-year-old understands, short sentences, natural flow, no template phrases, no numbered "
            "clues, numbers spelled out, '~' for a dramatic pause. Use ONLY facts from the claims; hedge Likely, "
            "show both sides of Disputed, mark Belief as belief. No invented quotes.\n"
            'Return JSON {"scenes":[{"n":1,"text":"","mood":"","claims":["C1"]}]}',
            system=rulebook(), temperature=0.85)
        written += res["scenes"]
        if cache:
            write_json(cache / "scenes.json", written)
        log(f"wrote scenes up to {batch[-1]['n']}")
    return written


def review_and_fix(topic, ledger, scenes):
    text = "\n".join(f"[{s['n']}|{s['mood']}] {s['text']}" for s in scenes)
    crit = ask(
        f"You are a strict, independent editor who did not write this. Check this documentary script about {topic} "
        "against the rulebook. Flag every scene that: a 15-year-old would not follow; sounds like a template or "
        "checklist; states a fact not in the claims or without the needed hedge; drags (no turn for 90 s); has a "
        "weak hook (scene 1) or weak ending; contains gore or sensational wording. Score the script 0-10 on: hook, "
        "clarity, flow, accuracy, ending.\n"
        'Return JSON {"scores":{"hook":0,"clarity":0,"flow":0,"accuracy":0,"ending":0},'
        '"fixes":[{"n":1,"problem":"","instruction":""}]}\n\n'
        f"CLAIMS:\n{ledger['claims']}\n\nSCRIPT:\n{text}", system=rulebook(), temperature=0.2, kind="check")
    fixes = crit.get("fixes", [])
    if fixes:
        res = ask(
            "Rewrite ONLY the scenes listed in FIXES, following each instruction and every rule. Keep the length "
            "and mood of each scene. Use only the claims.\n"
            'Return JSON {"scenes":[{"n":1,"text":"","mood":"","claims":[]}]}\n\n'
            f"FIXES:\n{fixes}\n\nCLAIMS:\n{ledger['claims']}\n\nSCRIPT:\n{text}", system=rulebook(), temperature=0.6)
        new = {s["n"]: s for s in res.get("scenes", [])}
        scenes = [new.get(s["n"], s) for s in scenes]
    return scenes, crit


def copy_check(scenes, research):
    """SOP D2.4: no run of 10+ words may match a source."""
    src = re.sub(r"[^a-z0-9 ]", " ", " ".join(research).lower())
    src = " ".join(src.split())
    hits = []
    for s in scenes:
        words = re.sub(r"[^a-z0-9 ]", " ", s["text"].lower()).split()
        for i in range(len(words) - 9):
            if " ".join(words[i:i + 10]) in src:
                hits.append(s["n"])
                break
    return sorted(set(hits))


def main(topic, notes=""):
    day = dt.date.today().isoformat()
    slug = slugify(topic, 45)
    earlier = sorted(p for p in VIDEOS.glob(f"*-{slug}") if (p / "progress").exists() and not (p / "script.json").exists())
    folder = earlier[-1] if earlier else VIDEOS / f"{day}-{slug}"  # an unfinished earlier run continues where it stopped
    folder.mkdir(parents=True, exist_ok=True)
    if os.getenv("GITHUB_OUTPUT"):  # tell the workflow the folder early, so progress is saved even if a step fails
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write(f"folder={folder.name}\n")
    cache = folder / "progress"
    cache.mkdir(exist_ok=True)
    research = read_json(cache / "research.json") or wiki_sources(topic)
    if not research:
        raise SystemExit(f"No research found for '{topic}'. Try a clearer topic name.")
    write_json(cache / "research.json", research)
    ledger = read_json(cache / "ledger.json") or build_ledger(topic, notes, research)
    write_json(cache / "ledger.json", ledger)
    log(len(ledger["claims"]), "usable claims")
    plan = read_json(cache / "plan.json") or plan_story(topic, ledger, notes)
    write_json(cache / "plan.json", plan)
    scenes = write_scenes(topic, ledger, plan, cache)
    scenes, crit = review_and_fix(topic, ledger, scenes)
    copied = copy_check(scenes, research)
    if copied:
        log("rewording scenes that copy a source:", copied)
        res = ask("Reword these scenes in completely fresh words (same facts, same length, same mood). No 10-word run "
                  "may match the original sources.\n" + str([s for s in scenes if s["n"] in copied]) +
                  '\nReturn JSON {"scenes":[{"n":1,"text":"","mood":"","claims":[]}]}', system=rulebook())
        new = {s["n"]: s for s in res.get("scenes", [])}
        scenes = [new.get(s["n"], s) for s in scenes]
    for s in scenes:
        if s.get("mood") not in moods.MOODS:
            s["mood"] = "curious"
    words = sum(len(s["text"].split()) for s in scenes)
    data = {"topic": topic, "owner_notes": notes, "made": day, "angle": ledger.get("our_angle"),
            "era_card": ledger.get("era_card"), "big_video_angles": ledger.get("big_video_angles"),
            "famous_people": ledger.get("famous_people_in_story", []), "title_options": plan.get("title_options"),
            "shape": plan.get("shape"), "scores": crit.get("scores"), "words": words, "scenes": scenes,
            "status": "draft", "ai_usage": USAGE}
    write_json(folder / "script.json", data)
    with open(folder / "CLAIMS.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "claim", "source_1", "source_2", "tier", "status", "used_in_scenes"])
        w.writeheader()
        for c in ledger["claims"]:
            used = [str(s["n"]) for s in scenes if c["id"] in (s.get("claims") or [])]
            w.writerow({k: c.get(k, "") for k in w.fieldnames[:-1]} | {"used_in_scenes": " ".join(used)})
    md = [f"# {topic}", "", f"**Angle:** {data['angle']}", f"**Era card:** {data['era_card']}",
          f"**Title options:** " + " | ".join(data["title_options"] or []), f"**Words:** {words} "
          f"(~{words / int(setting('TARGET_WPM', '155')):.1f} min)", f"**Editor scores:** {crit.get('scores')}", ""]
    md += [f"**{s['n']}. [{s['mood']}]** {s['text']}\n" for s in scenes]
    (folder / "SCRIPT.md").write_text("\n".join(md))
    (folder / "OWNER-NOTES.md").write_text(
        f"# Owner decisions — {topic}\n\n- {day}: topic chosen by owner. Notes: {notes or '-'}\n"
        "- (script approval, look/voice choices and final OK are added here)\n")
    print(folder.name)
    return folder


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
