import os
import time
import runpy
import builtins
import tempfile
import threading
import traceback
import gradio as gr
from PIL import Image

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
    "disfigured, misshapen limbs, fused fingers, still picture, messy background, walking backwards"
)
_QUALITY_PRESETS = {
    "360p": (640, 352, 24),
    "480p": (832, 480, 30),
    "720p": (1280, 704, 36),
    "1080p": (1280, 704, 40),
}


def _gpu_decorator(fn):
    if HAS_SPACES:
        return spaces.GPU(duration=180)(fn)
    return fn


@_gpu_decorator
def generate_video_local(prompt: str, quality: str = "480p", image_path: str | None = None) -> str:
    global _WAN_T2V, _WAN_I2V
    import torch
    import numpy as np
    from diffusers import AutoencoderKLWan, WanPipeline, WanImageToVideoPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    from diffusers.utils import export_to_video, load_image

    model_id = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
    if _WAN_T2V is None:
        vae = AutoencoderKLWan.from_pretrained(model_id, subfolder="vae", torch_dtype=torch.float32)
        pipe = WanPipeline.from_pretrained(model_id, vae=vae, torch_dtype=torch.bfloat16)
        pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=3.0)
        _WAN_T2V = pipe
        _WAN_I2V = WanImageToVideoPipeline(**pipe.components)

    w, h, steps = _QUALITY_PRESETS.get(quality, _QUALITY_PRESETS["480p"])

    if image_path and os.path.exists(image_path):
        _WAN_I2V.to("cuda")
        img = load_image(image_path).convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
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

    if quality == "1080p":
        up = []
        for fr in frames:
            if isinstance(fr, Image.Image):
                pil = fr
            else:
                arr = (np.clip(fr, 0, 1) * 255).astype("uint8") if getattr(fr, "dtype", None) != np.uint8 else fr
                pil = Image.fromarray(arr)
            up.append(pil.resize((1920, 1080), Image.Resampling.LANCZOS))
        frames = up

    fd, out_path = tempfile.mkstemp(suffix=".mp4", prefix="ruka_vid_")
    os.close(fd)
    export_to_video(frames, out_path, fps=16)
    return out_path


builtins.RUKA_GENERATE_VIDEO = generate_video_local


def _run_ruka():
    while True:
        try:
            print("[APP] Launching RUKA...", flush=True)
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
        v_out = gr.Video(label="Generated Clip")
    gr.Button("🎬 Generate").click(fn=generate_video_local, inputs=[p_in, q_in], outputs=v_out)

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)