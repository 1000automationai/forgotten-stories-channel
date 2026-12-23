"""Step 1: find the 3 best video ideas (free signals + free Gemini) and email them to the owner.

Signals (YOUTUBE-SYSTEM section 2): our carrier topic family, hot world news, Reddit history trends,
anniversaries in the coming weeks (Wikipedia "On this day"), and what we already made (never repeat).
"""
import datetime as dt
import xml.etree.ElementTree as ET

import requests

from .common import ROOT, VIDEOS, ask, log, notify, read_json, rulebook, setting

UA = {"User-Agent": "ForgottenStoriesFactory/1.0 (educational history channel; contact via GitHub)"}
FEEDS = [
    "https://www.reddit.com/r/history/top/.rss?t=week",
    "https://www.reddit.com/r/todayilearned/top/.rss?t=week",
    "https://www.reddit.com/r/AskHistorians/top/.rss?t=week",
    "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=history+anniversary&hl=en-US&gl=US&ceid=US:en",
]


def _rss_titles(url, n=15):
    try:
        x = ET.fromstring(requests.get(url, headers=UA, timeout=30).content)
    except Exception as e:
        log("feed failed", url, e)
        return []
    titles = [t.text for t in x.iter() if t.tag.endswith("title") and t.text]
    return titles[1:n + 1]


def _on_this_day(days=21):
    out = []
    today = dt.date.today()
    for k in range(3, days, 3):  # sample every 3rd day to stay light
        d = today + dt.timedelta(days=k)
        try:
            j = requests.get(f"https://api.wikimedia.org/feed/v1/wikipedia/en/onthisday/selected/{d.month:02d}/{d.day:02d}",
                             headers=UA, timeout=30).json()
            for ev in j.get("selected", [])[:6]:
                out.append(f"{d.isoformat()} ({d.year - int(ev.get('year', d.year))} years): {ev.get('text', '')[:160]}")
        except Exception as e:
            log("on-this-day failed", d, e)
    return out


def made_before():
    titles = []
    for meta in sorted(VIDEOS.glob("*/script.json")):
        titles.append((read_json(meta) or {}).get("topic", meta.parent.name))
    titles += [l.strip("- ").strip() for l in (ROOT / "ideas" / "PAST-VIDEOS.md").read_text().splitlines()
               if l.startswith("-")] if (ROOT / "ideas" / "PAST-VIDEOS.md").exists() else []
    return titles


def main():
    signals = {
        "carrier_theme": setting("CARRIER_THEME", "enemies showing humanity / one emotional moment in war"),
        "news_and_reddit": sum((_rss_titles(u) for u in FEEDS), []),
        "anniversaries_next_3_weeks": _on_this_day(),
        "already_made_do_not_repeat": made_before(),
    }
    res = ask(
        "Pick the 3 best ideas for our next long video. Score each idea on: fits the channel promise, "
        "ties to today's news or an upcoming anniversary, belongs to our carrier topic family (our best-performing "
        "Short), surprising to most viewers, enough reliable sources (Tier 1/2), ad-safe. A topic that matches 2+ "
        "signals ranks higher. Never repeat a topic we already made. For each give: title_idea, one_line_story, "
        "angle (what makes ours different from the big videos on it), why_now, best_sources (2, real books/archives/"
        "museums), risks (ad-safety, famous people we cannot show), suggested_release_day, why_click (one honest "
        "sentence: why a stranger scrolling YouTube would click THIS over the big videos on it; if there is no "
        "convincing answer, score the idea below 50), our_fingerprint (what only we add: a source we dug up, a "
        "map/timeline, where sources disagree, a human point of view), score (0-100).\n\n"
        f"SIGNALS:\n{signals}\n\nReturn JSON: {{\"ideas\": [ ... 3 items ... ]}}",
        system=rulebook(), temperature=0.8)
    ideas = sorted(res.get("ideas", []), key=lambda i: -float(i.get("score", 0)))[:3]
    lines = [f"# Video ideas — {dt.date.today().isoformat()}", "",
             "Pick one: Actions → **Make script** → Run workflow → paste the idea's title (or type your own topic).", ""]
    for n, i in enumerate(ideas, 1):
        lines += [f"## {n}. {i.get('title_idea')}  (score {i.get('score')})",
                  f"- Story: {i.get('one_line_story')}", f"- Our angle: {i.get('angle')}",
                  f"- Why someone would click: {i.get('why_click')}",
                  f"- Our fingerprint: {i.get('our_fingerprint')}",
                  f"- Why now: {i.get('why_now')}", f"- Sources: {i.get('best_sources')}",
                  f"- Risks: {i.get('risks')}", f"- Release: {i.get('suggested_release_day')}", ""]
    text = "\n".join(lines)
    (ROOT / "ideas").mkdir(exist_ok=True)
    (ROOT / "ideas" / f"{dt.date.today().isoformat()}.md").write_text(text)
    (ROOT / "ideas" / "latest.md").write_text(text)
    notify(f"Forgotten Stories: 3 video ideas for {dt.date.today():%d %b}", text)
    print(text)


if __name__ == "__main__":
    main()
