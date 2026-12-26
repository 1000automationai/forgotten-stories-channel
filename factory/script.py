"""Step 2: research -> claim ledger -> script (written for a 15-year-old) -> checks -> audio-only test.

Usage: python -m factory.script "topic or idea title" ["optional angle / owner notes"]
Output: videos/<date>-<slug>/ with script.json, SCRIPT.md, CLAIMS.csv, OWNER-NOTES.md (+ audio test in the Release)
"""
import csv
import json
import datetime as dt
import os
import re
import sys
import time

import requests

from . import moods
from .common import VIDEOS, ask, log, read_json, rulebook, setting, slugify, write_json, USAGE

UA = {"User-Agent": "ForgottenStoriesFactory/1.0 (educational history channel)"}
WIKI = "https://en.wikipedia.org/w/api.php"


# ------------------------------------------------------------------ research
def _wikitext(title):
    """One Wikipedia page; polite (pauses between requests) and never crashes the run if Wikipedia says 'slow down'."""
    for attempt in range(4):
        time.sleep(1.5 + attempt * 5)
        try:
            j = requests.get(WIKI, headers=UA, timeout=60, params={
                "action": "parse", "page": title, "prop": "wikitext", "format": "json", "redirects": 1}).json()
            return j.get("parse", {}).get("title", title), j.get("parse", {}).get("wikitext", {}).get("*", "")
        except (requests.RequestException, ValueError) as e:
            log(f"wikipedia busy for '{title}' ({str(e)[:60]}), retrying")
    return title, ""


def wiki_sources(topic, pages=3, linked=5, cap=40000):
    """Wikipedia is only used to FIND sources (Tier 3): we pass its wikitext so the cited books/archives come along.
    Reads the top search hits plus the pages the main article links to most (the people, units, places in the story)."""
    hits = requests.get(WIKI, headers=UA, timeout=30, params={
        "action": "query", "list": "search", "srsearch": topic, "srlimit": pages, "format": "json"}).json()
    texts, seen = [], set()
    titles = [h["title"] for h in hits.get("query", {}).get("search", [])]
    for i, t in enumerate(titles):
        title, wt = _wikitext(t)
        if not wt or title in seen:
            continue
        seen.add(title)
        texts.append(f"=== WIKIPEDIA ARTICLE: {title} ===\n{wt[:cap]}")
        log("research page:", title, len(wt), "chars")
        if i == 0:  # follow the main article's most-mentioned links
            body = re.sub(r"<ref[^>]*>.*?</ref>", "", wt, flags=re.S)
            links = re.findall(r"\[\[([^\]|#]+)", body)
            counts = {}
            for l in links:
                l = l.strip()
                if ":" in l or re.fullmatch(r"[0-9 ]+|[A-Z][a-z]+ \d+", l):
                    continue
                counts[l] = counts.get(l, 0) + 1
            for l, _ in sorted(counts.items(), key=lambda x: -x[1])[:linked * 2]:
                if len([t for t in texts]) >= pages + linked:
                    break
                if l in titles or l in seen:
                    continue
                lt, lwt = _wikitext(l)
                if 3000 < len(lwt) < 60000 and lt not in seen:  # >60k chars = broad general topic, not this story
                    seen.add(lt)
                    texts.append(f"=== WIKIPEDIA ARTICLE (linked): {lt} ===\n{lwt[:cap // 2]}")
                    log("research page (linked):", lt, len(lwt), "chars")
    return texts


def build_ledger(topic, angle, research):
    res = ask(
        f"TOPIC: {topic}\nOWNER'S ANGLE/NOTES: {angle or '(none)'}\n\n"
        "From the research below, build the CLAIM LEDGER for a 15–18 minute documentary. Include every fact the "
        "story could use: dates, numbers, names, places, quotes, causes, and every first/only/largest claim, plus "
        "human details (what people did, saw and said, as the sources describe). Aim for 40–70 claims when the research "
        "allows — a full 15-minute story needs many facts. For EACH claim give the underlying source(s) cited in the article's <ref> tags (author, "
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
def recent_shapes(n=5):
    """Shapes, openings and titles of our last videos, so each new video is planned differently (dynamic videos)."""
    out = []
    for f in sorted(VIDEOS.glob("*/script.json"), reverse=True):
        try:
            o = json.loads(f.read_text())
            out.append(f"- shape: {o.get('shape')} | title: {(o.get('title_options') or [''])[0]} | opening: "
                       + (o['scenes'][0]['text'][:200] if o.get('scenes') else ''))
        except Exception:
            pass
        if len(out) >= n:
            break
    return "\n".join(out) or "(none yet)"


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
        "DYNAMIC VIDEOS (owner rule): this video must FEEL different from our recent videos below. Pick a different "
        "story shape, a different kind of opening (scene, object, number, question, quote, letter, map, sound...) "
        "and a title that does not start like the recent ones. Topics may share a theme; the story and how it is "
        "told must differ. Name the opening kind in 'opening_kind'.\n"
        f"OUR RECENT VIDEOS:\n{recent_shapes()}\n"
        "STORY FROM RESEARCH (all-channel rule, trial from 27 Dec 2026), do these BEFORE choosing scenes:\n"
        "1. THEME: one or two words for the feeling under this story (greed, mercy, pride, fear, standing up to the "
        "strong...). Every scene serves it.\n"
        "2. EVENT WORTH TELLING: the single biggest moment in the claims (the turn, the choice, the collapse), in one "
        "sentence.\n"
        "3. WRITE BACKWARDS: ask what the viewer must know to FEEL that event; keep only those claims, people and "
        "scenes, cut the rest even if interesting (a shorter true story beats a padded one). Then order what is left "
        "so it builds toward the event (it may be teased in the opening).\n"
        "4. ONE MOMENT PER SCENE: give every scene its 'moment' (a surprise, detail, choice or hitting number that "
        "justifies it). No moment = merge or cut the scene.\n"
        "Optional: show the theme through 2-3 real people who handle it differently, only as the sources show them.\n"
        'Return JSON {"theme":"","event_worth_telling":"","shape":"","opening_kind":"","opening_question":"",'
        '"title_options":[""],"scenes":[{"n":1,"beat":"","moment":"","claims":["C1"],'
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
            f"THEME: {plan.get('theme', '')}\nEVENT WORTH TELLING (everything builds toward it): "
            f"{plan.get('event_worth_telling', '')}\n"
            "Each scene must land its planned 'moment' clearly.\n"
            f"ERA CARD: {ledger.get('era_card')}\nCLAIMS:\n{ledger['claims']}\n\nFULL PLAN:\n{scenes}\n\n"
            f"STORY SO FAR (end):\n{so_far or '(this is the start)'}\n\n"
            f"Write the narration for scenes {batch[0]['n']}–{batch[-1]['n']} only. Follow every storytelling rule: "
            "simple words a 15-year-old understands, short sentences, natural flow, no template phrases, no numbered "
            "clues, numbers spelled out, '~' for a dramatic pause. EVERY scene must be 100–130 words: add real detail from "
            "the claims, human moments and short explanations, never filler. Explain every special word (military, technical, "
            "foreign, place) in plain words the first time it appears ('flak — exploding shells fired up from the ground'). "
            "Use one unit system (feet and miles). Put the subscribe ask and the comment prompt at calm moments, never "
            "during peak tension. Use ONLY facts from the claims; hedge Likely, "
            "show both sides of Disputed, mark Belief as belief. No invented quotes.\n"
            'Return JSON {"scenes":[{"n":1,"text":"","mood":"","claims":["C1"]}]}',
            system=rulebook(), temperature=0.85)
        written += res["scenes"]
        if cache:
            write_json(cache / "scenes.json", written)
        log(f"wrote scenes up to {batch[-1]['n']}")
    return written


def _words(scenes):
    return sum(len(x["text"].split()) for x in scenes)


def expand_if_short(topic, ledger, plan, scenes, rounds=2):
    """Hard length rule (coded, not left to the AI's opinion): under MIN_WORDS -> expand with real facts, never filler."""
    target, minimum = int(setting("TARGET_WORDS", "2600")), int(setting("MIN_WORDS", "1900"))
    for r in range(rounds):
        n = _words(scenes)
        if n >= minimum:
            break
        used = {c for x in scenes for c in (x.get("claims") or [])}
        unused = [c for c in ledger["claims"] if c["id"] not in used]
        log(f"script is {n} words (minimum {minimum}) -> expanding, round {r + 1}")
        res = ask(
            f"TOPIC: {topic}\nSTORY SHAPE: {plan.get('shape')}\nThe script below is only {n} words; it must reach about "
            f"{target} words. Rewrite it as the FULL script: keep the story, order and voice, but deepen every scene with "
            "the UNUSED CLAIMS first, then more detail from the used claims, plain explanations of special words, the human "
            "side (what people saw, felt, feared — only as sources describe), and the stakes of each moment. You may add "
            "new scenes where the story has a gap. Every sentence must still come from the claims; no padding, no "
            "repetition, no invented quotes. Each scene 100–130 words.\n"
            'Return JSON {"scenes":[{"n":1,"text":"","mood":"","claims":["C1"]}]}\n\n'
            f"UNUSED CLAIMS:\n{unused}\n\nALL CLAIMS:\n{ledger['claims']}\n\nSCRIPT:\n"
            + "\n".join(f"[{x['n']}|{x['mood']}] {x['text']}" for x in scenes),
            system=rulebook(), temperature=0.7, max_tokens=24000)
        new = res.get("scenes") or []
        if _words(new) > n:
            scenes = [dict(x, n=i + 1) for i, x in enumerate(new)]
    return scenes


def review_and_fix(topic, ledger, scenes):
    text = "\n".join(f"[{s['n']}|{s['mood']}] {s['text']}" for s in scenes)
    crit = ask(
        f"You are a strict, independent editor who did not write this. Check this documentary script about {topic} "
        "against the rulebook. Flag every scene that: a 15-year-old would not follow; sounds like a template or "
        "checklist; states a fact not in the claims or without the needed hedge; drags (no turn for 90 s); has a "
        "weak hook (scene 1) or weak ending; contains gore or sensational wording; uses a special word (military, "
        "technical, foreign) without a plain explanation the first time; mixes units; puts the subscribe ask or comment "
        "prompt in a tense moment; states a Likely claim without a hedge; ends on a preachy line instead of echoing the "
        "opening image. Score the script 0-10 on: hook, "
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


def grounding_check(ledger, scenes):
    """Every factual sentence must be backed by the claim list; unsupported ones are hedged, corrected or cut."""
    res = ask(
        "You are a fact-checker who did not write this script. Compare EVERY sentence with the claim list. List each "
        "sentence that states a fact (event, number, name, quote, motive, order, detail of a scene) that the claims do "
        "not support, or that goes beyond them (invented detail, invented motive, invented dialogue). For each give the "
        "exact sentence and a replacement that either matches a claim, hedges it ('reportedly', 'according to…') if a "
        "claim partly supports it, or is an empty string to cut it. Atmosphere words (cold, fear) are fine.\n"
        'Return JSON {"fixes":[{"n":1,"sentence":"exact text","replacement":""}]}\n\n'
        f"CLAIMS:\n{ledger['claims']}\n\nSCRIPT:\n" + "\n".join(f"[{x['n']}] {x['text']}" for x in scenes),
        system=rulebook(), temperature=0.1)
    fixed = 0
    by_n = {x["n"]: x for x in scenes}
    for f in res.get("fixes", []):
        sc = by_n.get(f.get("n"))
        if sc and f.get("sentence") and f["sentence"] in sc["text"]:
            sc["text"] = " ".join(sc["text"].replace(f["sentence"], f.get("replacement", "")).split())
            fixed += 1
    log(f"grounding check: {fixed} unsupported sentences fixed")
    return scenes, fixed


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
    scenes = expand_if_short(topic, ledger, plan, scenes)
    write_json(cache / "scenes_expanded.json", scenes)
    scenes, crit = review_and_fix(topic, ledger, scenes)
    scenes, ungrounded = grounding_check(ledger, scenes)
    crit.setdefault("scores", {})["words_measured"] = _words(scenes)
    crit["scores"]["unsupported_sentences_fixed"] = ungrounded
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
            "shape": plan.get("shape"), "theme": plan.get("theme", ""),
            "event_worth_telling": plan.get("event_worth_telling", ""), "opening_kind": plan.get("opening_kind", ""), "scores": crit.get("scores"), "words": words, "scenes": scenes,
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
