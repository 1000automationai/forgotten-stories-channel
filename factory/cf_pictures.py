"""Free AI pictures through our Cloudflare Worker "fs-pictures" (Workers AI, FLUX.2; 10,000 free neurons a day,
about 60 full-size klein-4b pictures). No password anywhere: each call carries a GitHub-signed identity token
(OIDC, audience "fs-pictures"); the worker checks GitHub's signature and accepts only this repository.
The workflow job needs `permissions: id-token: write`."""
import base64
import json
import os
import sys
import time
from pathlib import Path

import requests

URL = "https://fs-pictures.1000automation-ai.workers.dev/make"
_tok = {"t": "", "at": 0}


def _identity():
    if _tok["t"] and time.time() - _tok["at"] < 240:
        return _tok["t"]
    u, bearer = os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL"), os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    if not u or not bearer:
        raise RuntimeError("no GitHub identity token (add 'permissions: id-token: write' to the workflow job)")
    r = requests.get(u + "&audience=fs-pictures", headers={"Authorization": "bearer " + bearer}, timeout=30)
    _tok.update(t=r.json()["value"], at=time.time())
    return _tok["t"]


def make(prompt, out, seed=None, model=None, width=1664, height=928, tries=3):
    body = {"prompt": prompt, "width": width, "height": height}
    if seed:
        body["seed"] = seed
    if model:
        body["model"] = model
    last = ""
    for k in range(tries):
        r = requests.post(URL, json=body, headers={"Authorization": "Bearer " + _identity()}, timeout=180)
        try:
            j = r.json()
        except Exception:
            j = {"error": r.text[:300]}
        if r.status_code == 200 and j.get("image"):
            Path(out).write_bytes(base64.b64decode(j["image"]))
            return True
        last = f"{r.status_code} {str(j.get('error'))[:300]}"
        print("cloudflare picture failed:", last, flush=True)
        if "4006" in last or "daily" in last.lower():  # free allowance used up for today
            break
        time.sleep(5 * (k + 1))
    raise RuntimeError("Cloudflare picture failed: " + last)


if __name__ == "__main__":  # test: python -m factory.cf_pictures spec.json outdir
    spec = json.load(open(sys.argv[1]))
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for model in spec.get("models", [None]):
        tag = (model or "@cf/black-forest-labs/flux-2-klein-4b").split("/")[-1]
        for sh in spec["shots"]:
            t = time.time()
            p = sh["prompt"] + " " + sh.get("style", "")
            try:
                make(p, out / f"{sh['id']}-{tag}.png", sh.get("seed"), model, spec.get("width", 1664), spec.get("height", 928))
                print(f"{sh['id']} {tag} {time.time() - t:.1f}s", flush=True)
            except RuntimeError as e:
                print(sh["id"], tag, e, flush=True)


def make_hf(prompt, out, seed=None, width=1664, height=928):
    """Back-up picture route when Cloudflare's free daily allowance is used up: FLUX.1 [schnell] through Hugging Face's
    free monthly credits (HF_TOKEN). Free accounts cannot be charged: when the credits are gone the call just fails.
    Made at 1344x752 (same 16:9 shape) and enlarged to the factory's full size."""
    import io
    import os
    import requests
    from PIL import Image
    tok = os.environ.get("HF_TOKEN")
    if not tok:
        raise RuntimeError("no HF_TOKEN")
    h = {"Authorization": f"Bearer {tok}"}
    w0, h0 = 1344, 752
    tries = [
        ("https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
         {"inputs": prompt[:1800], "parameters": {"width": w0, "height": h0, **({"seed": int(seed)} if seed else {})}}),
        ("https://router.huggingface.co/together/v1/images/generations",
         {"model": "black-forest-labs/FLUX.1-schnell", "prompt": prompt[:1800], "width": w0, "height": h0, "steps": 4,
          "response_format": "b64_json", **({"seed": int(seed)} if seed else {})}),
    ]
    last = ""
    for url, body in tries:
        try:
            r = requests.post(url, headers=h, json=body, timeout=180)
        except Exception as e:
            last = str(e)
            continue
        if r.status_code != 200:
            last = f"{r.status_code} {r.text[:200]}"
            continue
        data = r.content
        if r.headers.get("content-type", "").startswith("application/json"):
            import base64
            j = r.json()
            item = (j.get("data") or [{}])[0]
            if item.get("b64_json"):
                data = base64.b64decode(item["b64_json"])
            elif item.get("url"):
                data = requests.get(item["url"], timeout=120).content
            else:
                last = str(j)[:200]
                continue
        im = Image.open(io.BytesIO(data)).convert("RGB").resize((width, height), Image.LANCZOS)
        im.save(out)
        return out
    raise RuntimeError(f"Hugging Face picture failed: {last}")
