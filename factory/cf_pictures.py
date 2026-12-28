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


if __name__ == "__main__" and __import__("sys").argv[1:2] != ["hftest"]:  # test: python -m factory.cf_pictures spec.json outdir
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



HF_MODELS = ["black-forest-labs/FLUX.1-schnell", "black-forest-labs/FLUX.1-dev", "Qwen/Qwen-Image"]


def make_hf(prompt, out, seed=None, width=1664, height=928):
    """Back-up picture route when Cloudflare's free daily allowance is used up: Hugging Face's free monthly
    inference credits (HF_TOKEN), routed by the official huggingface_hub client to whichever provider serves the model.
    Free accounts cannot be charged: when the credits are gone the call just fails. Made in the same 16:9 shape and
    enlarged to the factory's full size."""
    import os
    from PIL import Image
    from huggingface_hub import InferenceClient
    tok = os.environ.get("HF_TOKEN")
    if not tok:
        raise RuntimeError("no HF_TOKEN")
    client = InferenceClient(provider="auto", api_key=tok, timeout=180)
    last = ""
    for model in [m for m in [os.environ.get("HF_PICTURE_MODEL")] if m] + HF_MODELS:
        try:
            kw = {"width": 1344, "height": 752}
            if seed:
                kw["seed"] = int(seed)
            try:
                im = client.text_to_image(prompt[:1800], model=model, **kw)
            except TypeError:
                kw.pop("seed", None)
                im = client.text_to_image(prompt[:1800], model=model, **kw)
            im.convert("RGB").resize((width, height), Image.LANCZOS).save(out)
            return out
        except Exception as e:
            last = f"{model}: {str(e)[:200]}"
            print("  back-up route:", last, flush=True)
    raise RuntimeError(f"Hugging Face picture failed: {last}")


if __name__ == "__main__" and len(__import__("sys").argv) > 1 and __import__("sys").argv[1] == "hftest":
    make_hf("A wooden cabin in a snowy pine forest at dusk, warm light in the window, cinematic photo, 1944", "hf_test.png", 7)
    print("OK hf_test.png")
