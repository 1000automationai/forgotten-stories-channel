"""Assemble the 4 hand-written Vincken Shorts (9:16, 45-50 s).
usage: python3 assemble.py <n> [draft]
  pictures: /home/claude/shorts2/pics/t<n>NN.* (vertical Flow pictures); with 'draft', long-video pictures are used.
"""
import json, re, subprocess, sys
from pathlib import Path
import numpy as np
from PIL import Image

sys.path.insert(0, "/home/claude/forgotten-stories-channel")
from factory import render, music, package  # noqa

REPO = Path("/home/claude/forgotten-stories-channel")
F = REPO / "videos/2026-12-27-fritz-vincken-christmas-eve-truce-remake"
S = Path(__import__("os").environ.get("SHORTS_DIR", "/home/claude/shorts2"))
VW, VH, FPS, END = 1080, 1920, 30, 2.5
TARGET = 47.5  # total length incl. end card


def sh(*a):
    subprocess.run([str(x) for x in a], check=True)


def words_of(t):
    return set(re.findall(r"[a-z]{4,}", t.lower()))


def main(n, draft):
    src = S / f"sv/shorts/short{n}"
    W = json.load(open(src / "words.json"))
    jobs = [j for j in json.load(open(F / "shorts/flow_jobs.json")) if j["id"].startswith(f"t{n}")]
    work = S / f"work{n}"
    work.mkdir(exist_ok=True)
    voice_len = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                               "-of", "csv=p=0", src / "voice.wav"]))
    tempo = min(1.0, max(0.9, voice_len / (TARGET - END)))
    D = voice_len / tempo
    for w in W:
        w["s"] /= tempo
        w["e"] /= tempo
    # pictures: equal share of words per picture, cut on word starts
    k = len(jobs)
    cuts = [0.0] + [W[round(i * len(W) / k)]["s"] for i in range(1, k)] + [D]
    pics = []
    if draft:
        pm = json.load(open(F / "flow/pic_map.json"))
        used = set()
        for i in range(k):
            chunk = " ".join(w["w"] for w in W if cuts[i] <= w["s"] < cuts[i + 1])
            cw = words_of(chunk + " " + jobs[i]["text"][:400])
            best = max((f for f in pm if not f.endswith(".mp4") and f not in used),
                       key=lambda f: len(cw & words_of(pm[f]["words"])))
            used.add(best)
            pics.append(F / "flow/pics" / best)
    else:
        for j in jobs:
            c = sorted((S / "pics").glob(j["id"] + ".*"))
            if not c:
                sys.exit(f"missing picture {j['id']}")
            pics.append(c[0])
    # frames: full-frame cover crop, quick punch-in at each cut then slow push
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{VW}x{VH}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                           "-pix_fmt", "yuv420p", str(work / "pic.mp4")], stdin=subprocess.PIPE)
    for i, p in enumerate(pics):
        im = Image.open(p).convert("RGB")
        bw, bh = 1296, 2304
        r = max(bw / im.width, bh / im.height)
        im = im.resize((round(im.width * r), round(im.height * r)), Image.LANCZOS)
        x0, y0 = (im.width - bw) // 2, (im.height - bh) // 2
        im = im.crop((x0, y0, x0 + bw, y0 + bh))
        nf = round(cuts[i + 1] * FPS) - round(cuts[i] * FPS)
        for f in range(nf):
            t = f / FPS
            z = 1.0 + 0.06 * max(0, 1 - t / 0.25) + 0.05 * (f / max(1, nf))  # punch then push
            cw, ch = bw / (1.2 * z) * 1.0, bh / (1.2 * z)
            cx, cy = bw / 2, bh / 2
            fr = im.resize((VW, VH), Image.BILINEAR, box=(cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2))
            ff.stdin.write(fr.tobytes())
    ff.stdin.close()
    ff.wait()
    # end card
    package._end_card(work / "end.png")
    sh("ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", work / "end.png", "-t", END, "-vf", "fps=30,format=yuv420p",
       "-c:v", "libx264", "-preset", "veryfast", work / "end.mp4")
    (work / "list.txt").write_text(f"file '{work / 'pic.mp4'}'\nfile '{work / 'end.mp4'}'\n")
    sh("ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", work / "list.txt", "-c", "copy",
       work / "joined.mp4")
    # audio: slowed voice + music (stinger at the second hook, 9-14 s)
    sh("ffmpeg", "-v", "error", "-y", "-i", src / "voice.wav", "-af", f"atempo={tempo:.4f}", "-ar", "48000",
       work / "voice.wav")
    starts = [w["s"] for k2, w in enumerate(W) if k2 and re.search(r"[.?!]\W*$", W[k2 - 1]["w"])]
    hook2 = next((s for s in starts if 9 <= s <= 14), 11.0)
    tl = {"duration": D + END, "scenes": [{"start": 0, "mood": "tense"}, {"start": hook2, "mood": "danger"}]}
    music.score(tl, work / "music.wav", seed=40 + n)
    music.mix(work / "voice.wav", work / "music.wav", work / "mix.wav")
    sh("ffmpeg", "-v", "error", "-y", "-i", work / "mix.wav", "-af", f"apad=pad_dur={END}", "-t", D + END,
       work / "audio.wav")
    # captions + headline for the first 3 s
    render.subtitles(W, work / "subs.ass", vertical=True, max_words=3)
    sj = json.load(open(F / "shorts/shorts.json"))["shorts"][n - 1]
    h1, h2 = sj["headline"]
    ass = (work / "subs.ass").read_text()
    ass = re.sub(r"Style: K,Anton,\d+,(.*),\d+,1\n", r"Style: K,Anton,124,\1,620,1\n", ass).replace(",1,4,1,2,60,60,", ",1,7,2,2,60,60,")
    ass = ass.replace("[Events]", "Style: H,Anton,132,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,1,0,"
                                  "3,6,0,8,50,50,260,1\nStyle: H2,Anton,132,&H0000B3FF,&H00FFFFFF,&H00000000,&H96000000,"
                                  "0,0,0,0,100,100,1,0,3,6,0,8,50,50,430,1\n\n[Events]")
    ass += (f"Dialogue: 1,0:00:00.00,0:00:03.20,H,,0,0,0,,{{\\fad(0,250)}}{h1}\n"
            f"Dialogue: 1,0:00:00.00,0:00:03.20,H2,,0,0,0,,{{\\fad(0,250)}}{h2}\n")
    (work / "subs.ass").write_text(ass)
    out = S / f"{'DRAFT-' if draft else ''}Vincken-Short-{n}.mp4"
    render.finish(work / "joined.mp4", work / "audio.wav", work / "subs.ass", out)
    print(n, f"tempo {tempo:.3f}", f"len {D + END:.1f}s", f"hook2 {hook2:.1f}s", [p.name for p in pics])


if __name__ == "__main__":
    main(int(sys.argv[1]), len(sys.argv) > 2)
