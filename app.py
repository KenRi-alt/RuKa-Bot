import os
import gc
import time
import runpy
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

_WAN_T2V = None
_WAN_I2V = None
_NEG_PROMPT = (
    "Bright tones, overexposed, static, blurred details, subtitles, style, works, "
    "paintings, images, overall gray, worst quality, low quality, JPEG compression residue, "
    "ugly, incomplete, extra fingers, poorly drawn hands, poorly drawn faces, deformed, "
    "disfigured, misshapen limbs, fused fingers, still picture, messy background, walking backwards, "
    "warped face, melted features, distorted anatomy, flickering, morphing"
)
# Base pixel budgets + step counts tuned for Wan2.2-TI2V-5B (flow_shift=5.0)
_QUALITY_PRESETS = {
    "360p": (640, 352, 28),
    "480p": (832, 480, 35),
    "720p": (1280, 704, 40),
    "1080p": (1280, 704, 40),
}


def _gpu_decorator(fn):
    if HAS_SPACES:
        return spaces.GPU(duration=180)(fn)
    return fn


def _fit_dims(src_w: int, src_h: int, quality: str) -> tuple[int, int]:
    """Preserves source image aspect ratio and rounds both sides to multiples of 32."""
    bw, bh, _ = _QUALITY_PRESETS.get(quality, _QUALITY_PRESETS["480p"])
    area = bw * bh
    ratio = max(0.45, min(2.2, src_w / max(1, src_h)))
    w = int(round(((area * ratio) ** 0.5) / 32)) * 32
    h = int(round(((area / ratio) ** 0.5) / 32)) * 32
    return max(256, w), max(256, h)


def _even_scale_1080(w: int, h: int) -> tuple[int, int]:
    """Upscales longest edge to 1920 keeping exact aspect ratio (even dims for H.264)."""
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
def generate_video_local(prompt: str, quality: str = "480p", image_path: str | None = None, duration: int = 5) -> str:
    global _WAN_T2V, _WAN_I2V
    temp_imgs: list[str] = []
    mp4_parts: list[str] = []
    try:
        import torch
        import numpy as np
        from diffusers import AutoencoderKLWan, WanPipeline, WanImageToVideoPipeline
        from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
        from diffusers.utils import export_to_video, load_image

        model_id = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
        if _WAN_T2V is None:
            print("[VID] Loading Wan2.2-TI2V-5B (flow_shift=5.0, expand_timesteps=True)...", flush=True)
            vae = AutoencoderKLWan.from_pretrained(model_id, subfolder="vae", torch_dtype=torch.float32)
            pipe = WanPipeline.from_pretrained(model_id, vae=vae, torch_dtype=torch.bfloat16)
            pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=5.0)
            _WAN_T2V = pipe
            i2v_kwargs = {k: v for k, v in pipe.components.items() if k != "expand_timesteps"}
            i2v_kwargs["expand_timesteps"] = True
            _WAN_I2V = WanImageToVideoPipeline(**i2v_kwargs)
            print(f"[VID] Ready! expand_timesteps={getattr(_WAN_I2V.config, 'expand_timesteps', None)}", flush=True)

        w, h, base_steps = _QUALITY_PRESETS.get(quality, _QUALITY_PRESETS["480p"])
        if image_path and os.path.exists(image_path):
            src_img = load_image(image_path).convert("RGB")
            w, h = _fit_dims(src_img.width, src_img.height, quality)

        chunks = max(1, min(3, int(duration) // 5))
        steps = min(base_steps, 28 if chunks == 3 else (32 if chunks == 2 else base_steps))
        cur_img_path = image_path
        up_size = _even_scale_1080(w, h) if quality == "1080p" else None

        for idx in range(chunks):
            is_i2v = bool(cur_img_path and os.path.exists(cur_img_path))
            print(f"[VID] Chunk {idx + 1}/{chunks} ({'I2V' if is_i2v else 'T2V'} • {w}x{h} • {steps} steps)", flush=True)
            with torch.inference_mode():
                if is_i2v:
                    _WAN_I2V.to("cuda")
                    raw_img = load_image(cur_img_path).convert("RGB")
                    # ImageOps.fit preserves aspect ratio with zero stretching
                    img = ImageOps.fit(raw_img, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.35))
                    frames = _WAN_I2V(
                        image=img,
                        prompt=prompt,
                        negative_prompt=_NEG_PROMPT,
                        height=h,
                        width=w,
                        num_frames=81,
                        num_inference_steps=steps,
                        guidance_scale=5.0,
                    ).frames[0]
                else:
                    _WAN_T2V.to("cuda")
                    frames = _WAN_T2V(
                        prompt=prompt,
                        negative_prompt=_NEG_PROMPT,
                        height=h,
                        width=w,
                        num_frames=81,
                        num_inference_steps=steps,
                        guidance_scale=5.0,
                    ).frames[0]

            raw_pil = []
            for fr in frames:
                if isinstance(fr, Image.Image):
                    raw_pil.append(fr.convert("RGB"))
                else:
                    arr = (np.clip(fr, 0, 1) * 255).astype("uint8") if getattr(fr, "dtype", None) != np.uint8 else fr
                    raw_pil.append(Image.fromarray(arr).convert("RGB"))

            # Save native-res last frame for chaining BEFORE any 1080p upscale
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


builtins.RUKA_GENERATE_VIDEO = generate_video_local


def _run_ruka():
    while True:
        try:
            print("[APP] Launching RUKA (Wan 2.2 TI2V-5B, auto-aspect, flow_shift=5.0)...", flush=True)
            runpy.run_module("RUKA", run_name="__main__")
        except Exception as e:
            traceback.print_exc()
            print(f"[APP] RUKA stopped ({e}), restarting in 5s...", flush=True)
            time.sleep(5)


threading.Thread(target=_run_ruka, daemon=True).start()

with gr.Blocks(title="Ruka Sarashina") as demo:
    gr.Markdown("# 🌸 Ruka Sarashina\nTelegram bot & Wan 2.2 TI2V (5B) Video Engine are online!")
    with gr.Row():
        p_in = gr.Textbox(label="Prompt", placeholder="A samurai dancing on ice, cinematic lighting...")
        q_in = gr.Dropdown(["360p", "480p", "720p", "1080p"], value="480p", label="Quality")
        d_in = gr.Dropdown([5, 10, 15], value=5, label="Duration (sec)")
        v_out = gr.Video(label="Generated Clip")
    gr.Button("🎬 Generate").click(fn=generate_video_local, inputs=[p_in, q_in, gr.State(None), d_in], outputs=v_out)

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)