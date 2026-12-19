# Forgotten Stories — video factory

This project makes Forgotten Stories videos on GitHub's free computers, using free AI (Google Gemini), the free
Kokoro voice and Modal's free monthly credit for AI pictures. Claude is used only for an optional script polish and
weekly improvements, so your Claude credits go much further.

All rules the factory follows are in [RULEBOOK.md](RULEBOOK.md) (a short version of the project's SCRIPT-RULEBOOK and
SOP parts D, E and G). Settings you may change are in [settings.txt](settings.txt).

## How a video is made (3 buttons, all under the **Actions** tab)

| Step | Button | What happens | Your part |
|---|---|---|---|
| 1 | **1 - Find video ideas** | Every 2 days: news, Reddit, upcoming anniversaries and our best topics → 3 ideas emailed to you | Pick one |
| 2 | **2 - Make script** | Research from real sources, claim ledger (CLAIMS.csv), script for a 15-year-old, independent check, copy check, audio-only test | Read SCRIPT.md, listen to the audio test |
| 3 | **3 - Build video**, mode `preview` | Only the hardest 15 seconds + 3 voices reading the same lines (cheap) | Watch, listen |
| 4 | **3 - Build video**, mode `full` | Archive photos, AI pictures and clips, voice, music, editing, karaoke subtitles, sync audit, 4 Shorts, 3 thumbnails, titles/description, monetization check | Download from Releases, upload as Unlisted, review, schedule |

You get an email (a GitHub "Issue") after each step with the links.

### To run a button
Actions tab → click the button's name on the left → **Run workflow** (grey button on the right) → fill the boxes →
green **Run workflow**.

## What stays with you (the owner)
Choosing the topic, approving the script, watching the preview, the final OK and uploading. These decisions are
saved in each video's OWNER-NOTES.md (proof of human creative input, SOP Part D1).

## Costs
- GitHub: free (this project is public, so its computers are free and unlimited).
- Gemini: free tier. The free daily limits are shared with your other channels that use the same key; the factory
  automatically switches to the next free model when one is used up.
- Modal: free $30/month. Each video is capped (settings.txt: MAX_MODAL_DOLLARS, MAX_AI_STILLS, MAX_AI_CLIPS); every
  report shows the estimated cost. Pictures are kept in a "work" Release so re-building a video does not pay twice.

## Folders
- `factory/` — the code. `factory/modal_gen.py` is the approved "Test 2" picture code (Z-Image-Turbo, Qwen-Image-Edit,
  LTX-2.5).
- `videos/<date-topic>/` — script, claims, owner notes and the Proof folder for each video. Big files (video, pictures)
  are on the **Releases** page.
- `ideas/` — idea lists and the list of videos already made.
