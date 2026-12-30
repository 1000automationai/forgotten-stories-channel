"""Simple Upgrades pictures on the same free Cloudflare worker (fs-pictures, GitHub identity, no password).
Reads requests/su-marcus/spec.json ([{id, prompt}]), skips pictures already in OUT, saves JPEGs.
Model order: FLUX.1-schnell (cheap, ~50 neurons) -> FLUX.2 klein -> Hugging Face free credits."""
import base64, io, json, os, sys, time
from pathlib import Path
import requests
from PIL import Image
from factory.cf_pictures import URL, _identity, make_hf

SPEC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
OUT.mkdir(parents=True, exist_ok=True)
MAXN = int(os.environ.get("MAXN", "400"))
W, H = 1664, 928


def save(raw, out):
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    im.save(out, quality=92)


def cf(prompt, model, seed):
    body = {"prompt": prompt[:2000], "model": model}
    if "schnell" not in model:  # schnell takes only prompt (its worker passes numbers as text)
        body.update(width=W, height=H, seed=seed)
    r = requests.post(URL, json=body, headers={"Authorization": "Bearer " + _identity()}, timeout=180)
    try:
        j = r.json()
    except Exception:
        j = {"error": r.text[:300]}
    if r.status_code == 200 and j.get("image"):
        return base64.b64decode(j["image"]), ""
    return None, f"{r.status_code} {str(j.get('error'))[:200]}"


shots = json.load(open(SPEC))
dead = set()
made = 0
for k, sh in enumerate(shots):
    out = OUT / f"{sh['id']}.jpg"
    if out.exists():
        try:
            w0, h0 = Image.open(out).size
        except Exception:
            w0 = h0 = 0
        if w0 >= 1000 and h0 >= 900:  # a real Cloudflare picture; Pollinations' small 1028x573 ones get remade
            continue
    if made >= MAXN:
        continue
    t = time.time(); ok = False
    for model in ["@cf/black-forest-labs/flux-1-schnell", "@cf/black-forest-labs/flux-2-klein-4b"]:
        if model in dead:
            continue
        for tr in range(2):
            raw, err = cf(sh["prompt"], model, 7000 + k)
            if raw:
                save(raw, out); ok = True; break
            print(sh["id"], model.split('/')[-1], err, flush=True)
            if "4006" in err or "daily" in err.lower() or "neuron" in err.lower():
                dead.add(model); break
            if "8007" in err or "flagged" in err.lower():
                break
            time.sleep(4)
        if ok:
            break
    if not ok and os.environ.get("POLLINATIONS", "0") == "1":
        import urllib.parse
        for tr in range(3):
            try:
                u = "https://image.pollinations.ai/prompt/" + urllib.parse.quote(sh["prompt"][:1500]) + \
                    f"?width={W}&height={H}&seed={7000 + k}&model=flux&nologo=true&private=true"
                r = requests.get(u, timeout=240)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                    save(r.content, out); ok = True; break
                print(sh["id"], "pollinations", r.status_code, r.text[:150], flush=True)
            except Exception as e:
                print(sh["id"], "pollinations", str(e)[:150], flush=True)
            time.sleep(20)
        time.sleep(6)
    if not ok and os.environ.get("HF_TOKEN") and "hf" not in dead:
        try:
            make_hf(sh["prompt"][:1800], str(out), 7000 + k); ok = True
        except Exception as e:
            print(sh["id"], "hf", str(e)[:200], flush=True)
            if "402" in str(e): dead.add("hf")
    if ok:
        made += 1
        print(f"{sh['id']} ok {time.time()-t:.1f}s", flush=True)
print("MADE", made, "HAVE", len(list(OUT.glob('*.jpg'))), "OF", len(shots), flush=True)
