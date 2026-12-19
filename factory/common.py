"""Shared helpers: settings, free Gemini calls with fallback, ffmpeg, files."""
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
VIDEOS = ROOT / "videos"
ASSETS = ROOT / "assets"
FONT = str(ASSETS / "Anton-Regular.ttf")


def _load_settings():
    vals = {}
    for line in (ROOT / "settings.txt").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    return vals


_S = _load_settings()


def setting(name, default=""):
    return os.getenv(name) or _S.get(name, default)


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def slugify(text, n=60):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].strip("-") or "video"


def run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(map(str, cmd))[:300]}\n{r.stderr[-2000:]}")
    return r.stdout


def duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path])
    return float(json.loads(out)["format"]["duration"])


def read_json(p, default=None):
    p = Path(p)
    return json.loads(p.read_text()) if p.exists() else default


def write_json(p, data):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(data, indent=1, ensure_ascii=False))


# ------------------------------------------------------------------ AI (free Gemini, optional Groq backup)
USAGE = {"calls": 0, "by_model": {}}


def _models(kind):
    key = "CHECK_MODELS" if kind == "check" else "GEMINI_MODELS"
    return [m.strip() for m in setting(key).split(",") if m.strip()]


def _image_part(img, max_w=1024):
    from PIL import Image
    im = img if hasattr(img, "save") else Image.open(img)
    im = im.convert("RGB")
    if im.width > max_w:
        im = im.resize((max_w, round(im.height * max_w / im.width)))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=80)
    return {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(b.getvalue()).decode()}}


def _parse_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"[\[{].*[\]}]", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def ask(prompt, system="", images=(), want_json=True, temperature=0.7, kind="write", max_tokens=16000):
    """Ask free Gemini; walks down the model list when one is busy or out of free quota."""
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise SystemExit("GEMINI_API_KEY secret is missing (GitHub -> Settings -> Secrets -> Actions)")
    parts = [{"text": prompt}] + [_image_part(i) for i in images]
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if want_json:
        body["generationConfig"]["responseMimeType"] = "application/json"
    last = ""
    for model in _models(kind):
        for attempt in range(3):
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  params={"key": key}, json=body, timeout=300)
            except requests.RequestException as e:
                last = str(e)
                time.sleep(10)
                continue
            if r.status_code == 200:
                try:
                    cand = r.json()["candidates"][0]
                    text = "".join(p.get("text", "") for p in cand["content"]["parts"])
                    USAGE["calls"] += 1
                    USAGE["by_model"][model] = USAGE["by_model"].get(model, 0) + 1
                    return _parse_json(text) if want_json else text
                except (KeyError, IndexError, json.JSONDecodeError) as e:
                    last = f"{model}: unreadable answer ({e})"
                    continue
            last = f"{model}: HTTP {r.status_code} {r.text[:200]}"
            if r.status_code in (429, 500, 503):
                if "PerDay" in r.text or "per day" in r.text.lower() or attempt == 2:
                    break  # this model's free daily allowance is used up -> next model
                time.sleep(30 * (attempt + 1))
                continue
            break
        log(f"[ai] {model} unavailable, trying next ({last[:120]})")
    if not images and os.getenv("GROQ_API_KEY"):
        return _groq(prompt, system, want_json, temperature)
    raise RuntimeError(f"All free AI models failed. Last error: {last}")


def _groq(prompt, system, want_json, temperature):
    log("[ai] using Groq backup")
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": setting("GROQ_MODEL", "openai/gpt-oss-120b"), "messages": msgs, "temperature": temperature}
    if want_json:
        body["response_format"] = {"type": "json_object"}
    r = requests.post("https://api.groq.com/openai/v1/chat/completions", json=body, timeout=300,
                      headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"})
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"]
    return _parse_json(text) if want_json else text


def rulebook():
    return (ROOT / "RULEBOOK.md").read_text()


# ------------------------------------------------------------------ GitHub notifications (free, emails the owner)
def notify(title, body):
    """Open a GitHub Issue so the owner gets an email. Silent outside GitHub Actions."""
    repo, token = os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_TOKEN")
    if not (repo and token):
        log("[notify]", title)
        return
    try:
        requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"title": title, "body": body[:60000]})
    except requests.RequestException as e:
        log("[notify] failed:", e)


def run_link():
    repo, rid = os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_RUN_ID")
    return f"https://github.com/{repo}/actions/runs/{rid}" if repo and rid else "(local run)"


if __name__ == "__main__":
    print(setting(sys.argv[1]) if len(sys.argv) > 1 else _S)
