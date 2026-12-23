"""
Free picture factory on Kaggle (2 x T4 GPUs, ~30 free GPU hours a week).
Same open models as the Modal version (history/fs_modal.py), adapted for 16 GB T4 cards:
  Z-Image-Turbo          -> stills + character portraits
  Qwen-Image-Edit-2511   -> the SAME character in every shot (4-bit, + Lightning 4/8-step add-on)
Moving clips (LTX, 22B) do not fit on free T4s; the editor animates the stills instead.

This file is sent to Kaggle by .github/workflows/kaggle_stills.yml with the spec embedded
(SPEC_B64 placeholder). Run there as:  python kaggle_stills.py            (main: splits work over 2 GPUs)
                                        python kaggle_stills.py worker N   (one GPU)
Results: /kaggle/working/out/*.png  (+ log.txt)
"""
import base64, io, json, os, subprocess, sys, time
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
from pathlib import Path

SPEC_B64 = "__SPEC_B64__"
OUT = Path("/kaggle/working/out"); OUT.mkdir(parents=True, exist_ok=True)
IW, IH = 1152, 640   # default; a spec can ask for more with "width"/"height" (e.g. 1664x928 full size)
LIGHTNING = ("lightx2v/Qwen-Image-Edit-2511-Lightning", "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors")
STYLE_DEFAULT = ("Photorealistic cinematic film still, natural film grain, realistic light, documentary reconstruction. "
                 "High detail, sharp focus. No text, no letters, no logos, no watermark.")

def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    with open(OUT / "log.txt", "a") as f: f.write(msg + "\n")

def spec():
    return json.loads(base64.b64decode(SPEC_B64).decode())

def style_for(s): return s.get("style") or STYLE_DEFAULT

def dtype():
    import torch
    # T4 has no native bf16 (it is emulated, so very slow), but bf16 avoids the fp16 overflow (black / NaN
    # images) some models get. A spec may ask for "dtype": "fp16" (fast on T4); a black picture switches back.
    return torch.float16 if spec().get("dtype") == "fp16" else torch.bfloat16

def size():
    sp = spec()
    return int(sp.get("width", IW)), int(sp.get("height", IH))

def quant(dt, eight):
    from diffusers.quantizers import PipelineQuantizationConfig
    four = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": dt}
    if eight == "transformer":  # 8-bit picture model (detail) + 4-bit text reader (fits a 16 GB T4 at full size)
        from diffusers import BitsAndBytesConfig as DBnb
        from transformers import BitsAndBytesConfig as TBnb
        return PipelineQuantizationConfig(quant_mapping={"transformer": DBnb(load_in_8bit=True),
                                                         "text_encoder": TBnb(**four)})
    if eight:
        return PipelineQuantizationConfig(quant_backend="bitsandbytes_8bit", quant_kwargs={"load_in_8bit": True},
                                          components_to_quantize=["transformer", "text_encoder"])
    return PipelineQuantizationConfig(quant_backend="bitsandbytes_4bit", quant_kwargs=four,
                                      components_to_quantize=["transformer", "text_encoder"])

def worker(n, total, phase="all"):
    import torch
    from PIL import Image
    sp = spec(); t0 = time.time(); dt = dtype()
    shots = [s for s in sp["shots"] if not (OUT / f"{s['id']}.png").exists()]
    plain = [s for s in shots if not s.get("refs")]
    edits = [s for s in shots if s.get("refs")]
    import diffusers.models.model_loading_utils as mlu
    mlu._caching_allocator_warmup = lambda *a, **k: None
    import diffusers.models.modeling_utils as mu
    if hasattr(mu, "_caching_allocator_warmup"):
        mu._caching_allocator_warmup = lambda *a, **k: None
    if phase == "q":
        return worker_q(n, total, sp, edits, t0, dt)
    # ---- phase 1: Z-Image (portraits on worker 0, plain stills split)
    from diffusers import ZImagePipeline
    # 4-bit transformer + text encoder: the full bf16 model (13.7 GB on the GPU) left no room for attention on a 16 GB T4
    W_, H_ = size()

    def load_z(dt_):
        p_ = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", quantization_config=quant(dt_, sp.get("z_8bit")),
                                            torch_dtype=dt_)
        p_.enable_model_cpu_offload()
        return p_
    zp = load_z(dt)
    log(f"[gpu{n}] Z-Image loaded ({'8-bit' if sp.get('z_8bit') else '4-bit'}, {dt}, {W_}x{H_}) {time.time()-t0:.0f}s")
    try:
        zp.vae.enable_tiling()
    except Exception:
        pass
    if n == 0:
        for name, c in sp["characters"].items():
            p = OUT / f"char_{name}.png"
            if p.exists(): continue
            if c.get("b64"):
                Image.open(io.BytesIO(base64.b64decode(c["b64"]))).convert("RGB").save(p); log(f"portrait {name} supplied"); continue
            g = torch.Generator("cpu").manual_seed(c["seed"])
            im = zp(prompt=c["prompt"], height=1344, width=768, num_inference_steps=9, guidance_scale=0.0, generator=g).images[0]
            im.save(p); log(f"[gpu{n}] portrait {name} {time.time()-t0:.0f}s")
        (OUT / ".chars_ready").write_text("ok")
    for s in plain[n::total]:
        t1 = time.time()
        for attempt in range(2):
            g = torch.Generator("cpu").manual_seed(s["seed"])
            im = zp(prompt=s["prompt"] + " " + style_for(s), height=H_, width=W_, num_inference_steps=9,
                    guidance_scale=0.0, generator=g).images[0]
            from PIL import ImageFilter, ImageChops, ImageStat
            g_ = im.convert("L").resize((416, 232))
            noise = ImageStat.Stat(ImageChops.difference(g_, g_.filter(ImageFilter.GaussianBlur(2)))).mean[0]
            if (g_.getextrema()[1] > 8 and noise < 18) or dt == torch.bfloat16:
                break
            log(f"[gpu{n}] broken picture in fp16 (black or noise {noise:.0f}): switching to bf16")  # fp16 overflow: slower but safe
            del zp; torch.cuda.empty_cache(); dt = torch.bfloat16; zp = load_z(dt)
        im.save(OUT / f"{s['id']}.png"); log(f"[gpu{n}] still {s['id']} {im.size[0]}x{im.size[1]} {time.time()-t1:.0f}s (total {time.time()-t0:.0f}s)")
    del zp; torch.cuda.empty_cache()

def worker_q(n, total, sp, edits, t0, dt):
    import torch
    from PIL import Image
    if not edits:
        return
    # diffusers pre-allocates a big GPU block while loading; on a 16 GB T4 with offload that block alone runs out of memory
    import diffusers.models.model_loading_utils as mlu
    mlu._caching_allocator_warmup = lambda *a, **k: None
    import diffusers.models.modeling_utils as mu
    if hasattr(mu, "_caching_allocator_warmup"):
        mu._caching_allocator_warmup = lambda *a, **k: None
    chars = {k: Image.open(OUT / f"char_{k}.png").convert("RGB") for k in sp["characters"]}
    # ---- phase 2: Qwen-Image-Edit, 4-bit so it fits a 16 GB T4
    from diffusers import QwenImageEditPlusPipeline
    from diffusers.quantizers import PipelineQuantizationConfig
    q = PipelineQuantizationConfig(quant_backend="bitsandbytes_4bit",
                                   quant_kwargs={"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": dt},
                                   components_to_quantize=["transformer", "text_encoder"])
    qp = QwenImageEditPlusPipeline.from_pretrained("Qwen/Qwen-Image-Edit-2511", quantization_config=q, torch_dtype=dt)
    fast = False
    try:
        qp.load_lora_weights(LIGHTNING[0], weight_name=LIGHTNING[1]); fast = True
    except Exception as e:
        log(f"[gpu{n}] lightning add-on failed: {e}")
    qp.enable_model_cpu_offload()
    for s in edits[n::total]:
        who = " ".join(f"The person in this picture is exactly the person from image {k + 1}: same face and hair."
                       for k, _ in enumerate(s["refs"]))
        kw = dict(image=[chars[r] for r in s["refs"]], prompt=f"16:9 widescreen. {s['prompt']} {who} {style_for(s)}",
                  negative_prompt="text, letters, watermark, blurry face, distorted face, extra fingers",
                  true_cfg_scale=1.0 if fast else 4.0, guidance_scale=1.0,
                  num_inference_steps=8 if fast else 30, generator=torch.Generator("cpu").manual_seed(s["seed"]))
        try:
            im = qp(height=size()[1], width=size()[0], **kw).images[0]
        except TypeError:
            im = qp(**kw).images[0].resize(size(), Image.LANCZOS)
        im.save(OUT / f"{s['id']}.png"); log(f"[gpu{n}] edit {s['id']} {time.time()-t0:.0f}s")
        torch.cuda.empty_cache()

def main():
    t0 = time.time()
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-U", "git+https://github.com/huggingface/diffusers",
                    "transformers", "accelerate", "bitsandbytes", "peft", "sentencepiece", "protobuf"], check=True)
    import torch
    n = 1  # one worker: two copies of the models ran out of the 29 GB RAM
    log(f"GPUs: {n} x {torch.cuda.get_device_name(0) if n else 'none'}; shots: {len(spec()['shots'])}")
    codes = []
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="0", PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True")
    for phase in ("z", "q"):  # one model per process, one after the other: fits the free GPU and RAM
        codes.append(subprocess.run([sys.executable, os.path.abspath(sys.argv[0]), "worker", "0", "1", phase], env=env).returncode)
    made = len(list(OUT.glob("*.png")))
    log(f"ALL DONE exit={codes} pictures={made} in {time.time()-t0:.0f}s")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        worker(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4] if len(sys.argv) > 4 else "all")
    else:
        main()
