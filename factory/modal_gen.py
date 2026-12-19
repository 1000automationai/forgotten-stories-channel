"""
Forgotten Stories (history channel) - visual test on Modal (free monthly credit).

Same open models as the Daily Drama Day pilot, but 16:9 widescreen:
  Z-Image-Turbo (Apache-2.0)        -> sharp full-HD stills, character portraits
  Qwen-Image-Edit-2511 (Apache-2.0) -> the SAME child (Maria / Anthony) in every shot
  LTX-2.5 distilled (open weights)  -> 5-second moving clips from the stills
Run: modal run history/fs_modal.py --spec history/fs_test_spec.json --out-dir fs_out
"""
import io
import json
import os
import time
from pathlib import Path

import modal

app = modal.App("fs-factory")
HF_SECRET = modal.Secret.from_name("hf-token")

IW, IH = 1664, 928        # still images (16:9, divisible by 16)
W, H = 1280, 704          # LTX clip size (16:9, divisible by 64)
FRAMES, FPS = 121, 24     # 5.04 s

# ---------------------------------------------------------------- images container (same as DDD pilot)
def _dl_image_models():
    from huggingface_hub import snapshot_download
    for repo in ("Tongyi-MAI/Z-Image-Turbo", "Qwen/Qwen-Image-Edit-2511"):
        snapshot_download(repo, token=os.environ.get("HF_TOKEN"))

LIGHTNING = ("lightx2v/Qwen-Image-Edit-2511-Lightning", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors")

def _dl_lightning():
    from huggingface_hub import hf_hub_download
    hf_hub_download(LIGHTNING[0], LIGHTNING[1], token=os.environ.get("HF_TOKEN"))

img_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git")
    .pip_install("torch", "transformers", "accelerate", "safetensors", "sentencepiece",
                 "pillow", "protobuf", "huggingface_hub[hf_transfer]",
                 "git+https://github.com/huggingface/diffusers")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1", "HF_HOME": "/models"})
    .run_function(_dl_image_models, secrets=[HF_SECRET], timeout=3600)
    .pip_install("torchvision", "peft")
    .run_function(_dl_lightning, secrets=[HF_SECRET], timeout=3600)
)

# ---------------------------------------------------------------- LTX container (same as DDD pilot)
LTX_FILES = {
    "transformer": "diffusion_models/ltx-2.5-22b-distilled-transformer-bf16.safetensors",
    "text": "text_encoders/gemma4-12b-with-proj-ltx-2.5-bf16.safetensors",
    "vvae": "vae/ltx-2.5-video-vae-bf16.safetensors",
    "avae": "vae/ltx-2.5-audio-vae-bf16.safetensors",
    "up": "latent_upscale_models/ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors",
    "dur": "model_patches/ltx-2.5-duration-head-bf16.safetensors",
}
LTX_DIR = "/models/ltx-2.5"

def _dl_ltx():
    from huggingface_hub import hf_hub_download
    for f in LTX_FILES.values():
        try:
            hf_hub_download("Lightricks/LTX-2.5", f, local_dir=LTX_DIR, token=os.environ.get("HF_TOKEN"))
        except Exception as e:
            print("download skipped:", f, e)

ltx_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg", "build-essential")
    .pip_install("uv")
    .run_commands(
        "git clone --depth 1 https://github.com/Lightricks/LTX-2.git /ltx",
        "cd /ltx && ls packages && uv pip install --system -e packages/ltx-core -e packages/ltx-pipelines",
    )
    .pip_install("huggingface_hub[hf_transfer]")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
    .run_function(_dl_ltx, secrets=[HF_SECRET], timeout=3600)
)

STYLE = ("Cinematic film still from a high-budget historical drama set in Boston in January 1919, shot on 35mm film, "
         "realistic natural light, period-accurate clothing and buildings, muted true-to-life colours with warm tones, "
         "subtle film grain, sharp focus, highly detailed faces with natural skin. Not CGI, not a cartoon, not a painting. "
         "No text, no signs, no letters, no watermark. No modern objects: no cars after the period, no plastic, no modern clothes.")
STYLE_MODERN = ("Cinematic documentary film still, present day, shot on a modern cinema camera, realistic natural light, true-to-life "
                "colours, sharp focus, natural skin. Not CGI, not a cartoon. No readable text, no logos, no watermark.")
def style_for(s):
    if s.get("style"): return s["style"]
    return STYLE_MODERN if s.get("era") == "modern" else STYLE

# ================================================================= STILLS
@app.function(image=img_image, gpu="H100", timeout=3600)
def make_stills(spec: dict) -> dict:
    import torch
    from PIL import Image
    t0 = time.time()
    out = {}

    def png(im):
        b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

    from diffusers import ZImagePipeline
    zp = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16).to("cuda")
    chars = {}
    for name, c in spec["characters"].items():
        g = torch.Generator("cuda").manual_seed(c["seed"])
        im = zp(prompt=c["prompt"], height=1344, width=768, num_inference_steps=9, guidance_scale=0.0, generator=g).images[0]
        chars[name] = im; out[f"char_{name}.png"] = png(im)
        print(f"portrait {name} ({time.time()-t0:.0f}s)", flush=True)
    for s in spec["shots"]:
        if s.get("refs"):
            continue
        g = torch.Generator("cuda").manual_seed(s["seed"])
        im = zp(prompt=s["prompt"] + " " + style_for(s), height=IH, width=IW, num_inference_steps=9,
                guidance_scale=0.0, generator=g).images[0]
        out[f"{s['id']}.png"] = png(im)
        print(f"still {s['id']} ({time.time()-t0:.0f}s)", flush=True)
    del zp; torch.cuda.empty_cache()
    if not any(s.get("refs") for s in spec["shots"]):
        print(f"STILLS TOTAL {time.time()-t0:.0f}s (no character shots, edit model skipped)", flush=True)
        return out

    from diffusers import QwenImageEditPlusPipeline
    qp = QwenImageEditPlusPipeline.from_pretrained("Qwen/Qwen-Image-Edit-2511", torch_dtype=torch.bfloat16).to("cuda")
    fast = False
    try:
        qp.load_lora_weights(LIGHTNING[0], weight_name=LIGHTNING[1]); fast = True
    except Exception as e:
        print("lightning add-on failed:", e, flush=True)
    for s in spec["shots"]:
        if not s.get("refs"):
            continue
        who = " ".join(f"The person in this picture is exactly the person from image {k + 1}: same face and hair."
                       for k, _ in enumerate(s["refs"]))
        kw = dict(image=[chars[r] for r in s["refs"]], prompt=f"16:9 widescreen. {s['prompt']} {who} {style_for(s)}",
                  negative_prompt="text, letters, watermark, blurry face, distorted face, extra fingers",
                  true_cfg_scale=1.0 if fast else 4.0, guidance_scale=1.0,
                  num_inference_steps=8 if fast else 40, generator=torch.Generator("cuda").manual_seed(s["seed"]))
        try:
            im = qp(height=IH, width=IW, **kw).images[0]
        except TypeError:
            im = qp(**kw).images[0].resize((IW, IH), Image.LANCZOS)
        out[f"{s['id']}.png"] = png(im)
        print(f"still {s['id']} with character ({time.time()-t0:.0f}s)", flush=True)
    print(f"STILLS TOTAL {time.time()-t0:.0f}s", flush=True)
    return out

# ================================================================= CLIPS
def _fit(png_bytes, path):
    from PIL import Image
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    s = max(W / im.width, H / im.height)
    im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    l, t = (im.width - W) // 2, (im.height - H) // 2
    im.crop((l, t, l + W, t + H)).save(path)

def _args(c, quant):
    p = {k: f"{LTX_DIR}/{v}" for k, v in LTX_FILES.items()}
    a = ["--transformer-path", p["transformer"], "--text-encoder-path", p["text"], "--video-vae-path", p["vvae"],
         "--audio-vae-path", p["avae"], "--spatial-upsampler-path", p["up"], "--height", str(H), "--width", str(W),
         "--frame-rate", str(FPS), "--num-frames", str(FRAMES)]
    if Path(p["dur"]).exists():
        a += ["--duration-head-path", p["dur"]]
    if quant:
        a += ["--quantization", "fp8-cast"]
    return a + ["--image", c["img_path"], "0", "1.0", "--prompt", c["prompt"], "--seed", str(c["seed"]),
                "--output-path", c["out_path"]]

def _run_distilled(clips, quant):
    import sys
    import torch
    from ltx_core.model.video_vae import AUTO_TILING, get_video_chunks_number
    from ltx_pipelines.distilled import DistilledPipeline
    from ltx_pipelines.utils.args import (add_generated_keyframes_arg, default_2_stage_distilled_arg_parser,
                                          resolve_cli_params)
    from ltx_pipelines.utils.media_io import encode_video, resolve_hdr_color_space, vae_dtype_for_hdr

    def parse(argv):
        sys.argv = ["ltx"] + argv
        params = resolve_cli_params(distilled=True)
        return add_generated_keyframes_arg(default_2_stage_distilled_arg_parser(
            params=params, supports_auto_duration=True)).parse_args(argv)
    pipe = None
    for c in clips:
        if Path(c["out_path"]).exists():
            continue
        t = time.time(); args = parse(_args(c, quant))
        if pipe is None:
            pipe = DistilledPipeline(model_paths=args.model_paths, spatial_upsampler_path=args.spatial_upsampler_path,
                                     loras=(), quantization=args.quantization, compilation_config=args.compile,
                                     offload_mode=args.offload_mode,
                                     prompt_enhancer_gemma_root=args.prompt_enhancer_gemma_root,
                                     diffvae_optimization=args.diffvae_optimization)
        with torch.inference_mode():
            hdr = resolve_hdr_color_space(images=args.images, hdr=args.hdr)
            res = pipe(prompt=args.prompt, seed=args.seed, height=args.height, width=args.width,
                       num_frames=args.num_frames, frame_rate=args.frame_rate, images=args.images,
                       vae_dtype=vae_dtype_for_hdr(hdr, torch.bfloat16), color_space=hdr, enhance_prompt=False,
                       enhance_static_cache=False, tiling_config=AUTO_TILING, generated_keyframes=0)
            encode_video(video=res.video, fps=args.frame_rate, audio=res.audio, output_path=args.output_path,
                         video_chunks_number=get_video_chunks_number(res.num_frames, res.tiling_config),
                         color_space=hdr)
        print(f"{c['name']} done in {time.time()-t:.0f}s", flush=True)

def _run_cli(clips, quant):
    import subprocess
    for c in clips:
        if Path(c["out_path"]).exists():
            continue
        subprocess.run(["python", "-m", "ltx_pipelines.distilled"] + _args(c, quant), check=True)

@app.function(image=ltx_image, gpu="H100", timeout=3600)
def make_clips(clips: list) -> dict:
    import gc
    import traceback
    t0 = time.time()
    for k, c in enumerate(clips):
        c["img_path"] = f"/tmp/in_{k}.png"; c["out_path"] = f"/tmp/{c['name']}.mp4"
        _fit(c["image"], c["img_path"])
    for runner in (_run_distilled, _run_cli):
        ok = False
        for quant in (False, True):
            try:
                runner(clips, quant); ok = True; break
            except Exception:
                traceback.print_exc(); gc.collect()
        if ok:
            break
    print(f"CLIPS TOTAL {time.time()-t0:.0f}s", flush=True)
    return {c["name"]: Path(c["out_path"]).read_bytes() for c in clips if Path(c["out_path"]).exists()}

MOTION = (" Realistic natural motion, steady cinematic camera, period drama. Nobody talks; mouths stay closed. "
          "No text, no subtitles, no captions on screen.")
MOTION_MODERN = (" Realistic natural motion, steady documentary camera, present day. Nobody talks; mouths stay closed. "
                 "No text, no subtitles, no captions on screen.")

@app.local_entrypoint()
def main(spec: str = "history/fs_test_spec.json", out_dir: str = "fs_out"):
    sp = json.loads(Path(spec).read_text())
    out = Path(out_dir); out.mkdir(exist_ok=True)
    t0 = time.time()
    for name, data in make_stills.remote(sp).items():
        (out / name).write_bytes(data)
    print(f"stills saved ({time.time()-t0:.0f}s)", flush=True)
    clips = [{"name": f"clip_{s['id']}", "image": (out / f"{s['id']}.png").read_bytes(), "seed": s["seed"] + 7,
              "prompt": s["motion"] + (s.get("motion_style") or (MOTION_MODERN if s.get("era") == "modern" else MOTION))} for s in sp["shots"] if s.get("motion") and (out / f"{s['id']}.png").exists()]
    chunks = [clips[k::4] for k in range(4) if clips[k::4]]
    for res in make_clips.map(chunks):
        for name, v in res.items():
            (out / f"{name}.mp4").write_bytes(v)
    print(f"ALL DONE {len(list(out.glob('clip_*.mp4')))}/{len(clips)} clips in {time.time()-t0:.0f}s", flush=True)
