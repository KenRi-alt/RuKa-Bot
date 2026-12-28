import os
import gc
import time
import runpy
import inspect
import builtins
import tempfile
import threading
import traceback
import subprocess
import gradio as gr
from PIL import Image, ImageOps

try:
    import spaces
    HAS_SPACES = True
except Exception:
    HAS_SPACES = False

os.environ["PORT"] = "8765"

_MODEL_ID = "magespace/Wan2.2-I2V-A14B-Lightning-Diffusers"
_WAN_I2V = None
_CURRENT_SHIFT = None
_WEIGHTS_READY = False
_DL_LOCK = threading.Lock()

_NEG_PROMPT = (
    "色调艳丽, 过曝, 静态, 细节模糊不清, 字幕, 风格, 作品, 画作, 画面, 静止, 整体发灰, "
    "最差质量, 低质量, JPEG压缩残留, 丑陋的, 残缺的, 多余的手指, 画得不好的手部, 画得不好的脸部, "
    "畸形的, 毁容的, 形态畸形的肢体, 手指融合, 静止不动的画面, 杂乱的背景, 三条腿, 倒着走, "
    "warped face, melted eyes, deformed limbs, extra fingers, flickering, morphing, lowres"
)
# (width, height, lightning_steps, flow_shift)
_QUALITY_PRESETS = {
    "360p": (640, 352, 4, 3.0),
    "480p": (832, 480, 4, 3.0),
    "720p": (1280, 704, 6, 5.0),
    "1080p": (1280, 704, 6, 5.0),
}


def _gpu_decorator(fn):
    if HAS_SPACES:
        return spaces.GPU(duration=150)(fn)
    return fn


def _ensure_weights_cached():
    """Downloads 68.8GB weights on CPU first so 0s of ZeroGPU quota is burned downloading."""
    global _WEIGHTS_READY
    if _WEIGHTS_READY:
        return
    with _DL_LOCK:
        if _WEIGHTS_READY:
            return
        from huggingface_hub import snapshot_download
        print(f"[VID] Pre-caching {_MODEL_ID} on CPU (uses 0s GPU quota)...", flush=True)
        snapshot_download(repo_id=_MODEL_ID, ignore_patterns=["*.md", "assets/*"])
        _WEIGHTS_READY = True
        print("[VID] Weights cached locally!", flush=True)


def _fit_dims(src_w: int, src_h: int, quality: str, mod_val: int = 16) -> tuple[int, int]:
    bw, bh, _, _ = _QUALITY_PRESETS.get(quality, _QUALITY_PRESETS["480p"])
    area = bw * bh
    ratio = max(0.45, min(2.2, src_w / max(1, src_h)))
    step = max(16, int(mod_val))
    w = max(256, int(round(((area * ratio) ** 0.5) / step)) * step)
    h = max(256, int(round(((area / ratio) ** 0.5) / step)) * step)
    return w, h


def _even_scale_1080(w: int, h: int) -> tuple[int, int]:
    scale = 1920 / max(w, h)
    nw = max(2, int(round((w * scale) / 2)) * 2)
    nh = max(2, int(round((h * scale) / 2)) * 2)
    return nw, nh


def _concat_mp4s(parts: list[str]) -> str:
    import imageio_ffmpeg

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    fd_l, list_path = tempfile.mkstemp(suffix=".txt", prefix="ruka_list_")
    os.close(fd_l)
    fd_o, out_path = tempfile.mkstemp(suffix=".mp4", prefix="ruka_vid_")
    os.close(fd_o)
    try:
        with open(list_path, "w", encoding="utf-8") as f:
            for p in parts:
                safe_p = p.replace("'", "'\\''")
                f.write(f"file '{safe_p}'\n")
        subprocess.run(
            [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", list_path, "-c", "copy", out_path],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return out_path
    finally:
        if os.path.exists(list_path):
            try:
                os.remove(list_path)
            except Exception:
                pass


@_gpu_decorator
def _run_i2v_gpu(image_path: str, prompt: str, quality: str = "480p", duration: int = 5) -> str:
    global _WAN_I2V, _CURRENT_SHIFT
    temp_imgs: list[str] = []
    mp4_parts: list[str] = []
    try:
        if not image_path or not os.path.exists(image_path):
            return "ERR:ValueError: Starting keyframe image is missing."

        import torch
        import numpy as np
        from diffusers import WanImageToVideoPipeline
        from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
        from diffusers.utils import export_to_video, load_image

        if _WAN_I2V is None:
            print(f"[VID] Loading {_MODEL_ID}...", flush=True)
            pipe = WanImageToVideoPipeline.from_pretrained(_MODEL_ID, torch_dtype=torch.bfloat16)
            vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3) if torch.cuda.is_available() else 0
            print(f"[VID] Detected VRAM: {vram_gb:.1f} GB", flush=True)
            if vram_gb >= 85:
                pipe.to("cuda")
            else:
                pipe.enable_model_cpu_offload()
            _WAN_I2V = pipe
            _CURRENT_SHIFT = None

        _, _, steps, shift = _QUALITY_PRESETS.get(quality, _QUALITY_PRESETS["480p"])
        if _CURRENT_SHIFT != shift:
            _WAN_I2V.scheduler = UniPCMultistepScheduler.from_config(_WAN_I2V.scheduler.config, flow_shift=shift)
            _CURRENT_SHIFT = shift

        mod_val = _WAN_I2V.vae_scale_factor_spatial * _WAN_I2V.transformer.config.patch_size[1]
        src_img = load_image(image_path).convert("RGB")
        w, h = _fit_dims(src_img.width, src_img.height, quality, mod_val=mod_val)
        up_size = _even_scale_1080(w, h) if quality == "1080p" else None

        chunks = max(1, min(3, int(duration) // 5))
        call_params = inspect.signature(_WAN_I2V.__call__).parameters
        extra_kw = {"guidance_scale_2": 1.0} if "guidance_scale_2" in call_params else {}
        cur_img_path = image_path

        for idx in range(chunks):
            print(f"[VID] MoE-I2V Chunk {idx + 1}/{chunks} • {w}x{h} • {steps} steps • shift={shift}", flush=True)
            raw_img = load_image(cur_img_path).convert("RGB")
            img = ImageOps.fit(raw_img, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.35))
            with torch.inference_mode():
                frames = _WAN_I2V(
                    image=img,
                    prompt=prompt,
                    negative_prompt=_NEG_PROMPT,
                    height=h,
                    width=w,
                    num_frames=81,
                    num_inference_steps=steps,
                    guidance_scale=1.0,
                    **extra_kw,
                ).frames[0]

            raw_pil = []
            for fr in frames:
                if isinstance(fr, Image.Image):
                    raw_pil.append(fr.convert("RGB"))
                else:
                    arr = (np.clip(fr, 0, 1) * 255).astype("uint8") if getattr(fr, "dtype", None) != np.uint8 else fr
                    raw_pil.append(Image.fromarray(arr).convert("RGB"))

            if idx + 1 < chunks:
                fd_i, last_png = tempfile.mkstemp(suffix=".png", prefix="ruka_last_")
                os.close(fd_i)
                raw_pil[-1].save(last_png, format="PNG")
                temp_imgs.append(last_png)
                cur_img_path = last_png

            out_pil = [im.resize(up_size, Image.Resampling.LANCZOS) for im in raw_pil] if up_size else raw_pil
            fd_v, mp4_p = tempfile.mkstemp(suffix=".mp4", prefix="ruka_chunk_")
            os.close(fd_v)
            export_to_video(out_pil, mp4_p, fps=16)
            mp4_parts.append(mp4_p)

            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

        if len(mp4_parts) == 1:
            return mp4_parts[0]

        merged = _concat_mp4s(mp4_parts)
        for p in mp4_parts:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        return merged
    except Exception as e:
        traceback.print_exc()
        return f"ERR:{type(e).__name__}: {e}"
    finally:
        for img_p in temp_imgs:
            if os.path.exists(img_p):
                try:
                    os.remove(img_p)
                except Exception:
                    pass


def generate_video_local(prompt: str, quality: str = "480p", image_path: str | None = None, duration: int = 5) -> str:
    """Thin CPU pre-cache wrapper before calling the Gradio-registered ZeroGPU function."""
    try:
        _ensure_weights_cached()
    except Exception as e:
        traceback.print_exc()
        return f"ERR:DownloadError: {e}"
    return _run_i2v_gpu(image_path, prompt, quality, duration)


builtins.RUKA_GENERATE_VIDEO = generate_video_local


def _run_ruka():
    while True:
        try:
            print(f"[APP] Launching RUKA ({_MODEL_ID})...", flush=True)
            runpy.run_module("RUKA", run_name="__main__")
        except Exception as e:
            traceback.print_exc()
            print(f"[APP] RUKA stopped ({e}), restarting in 5s...", flush=True)
            time.sleep(5)


threading.Thread(target=_run_ruka, daemon=True).start()

with gr.Blocks(title="Ruka Sarashina") as demo:
    gr.Markdown("# 🌸 Ruka Sarashina\nTelegram bot & **Wan 2.2 I2V-A14B Lightning (27B MoE)** Engine are online!")
    with gr.Row():
        im_in = gr.Image(type="filepath", label="Keyframe Image (I2V)")
        with gr.Column():
            p_in = gr.Textbox(label="Motion Prompt", placeholder="Smooth dynamic anime fight motion, camera tracking...")
            q_in = gr.Dropdown(["360p", "480p", "720p", "1080p"], value="480p", label="Quality")
            d_in = gr.Dropdown([5, 10, 15], value=5, label="Duration (sec)")
            btn = gr.Button("🎬 Generate")
        v_out = gr.Video(label="Generated Clip")
    btn.click(fn=_run_i2v_gpu, inputs=[im_in, p_in, q_in, d_in], outputs=v_out)

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)