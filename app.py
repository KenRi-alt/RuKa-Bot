import os
import time
import runpy
import builtins
import tempfile
import threading
import traceback
import gradio as gr

try:
    import spaces
    HAS_SPACES = True
except Exception:
    HAS_SPACES = False

os.environ["PORT"] = "8765"

_WAN_PIPE = None
_NEG_PROMPT = (
    "Bright tones, overexposed, static, blurred details, subtitles, style, works, "
    "paintings, images, overall gray, worst quality, low quality, JPEG compression residue, "
    "ugly, incomplete, extra fingers, poorly drawn hands, poorly drawn faces, deformed, "
    "disfigured, misshapen limbs, fused fingers, still picture, messy background, walking backwards"
)


def _gpu_decorator(fn):
    if HAS_SPACES:
        return spaces.GPU(duration=120)(fn)
    return fn


@_gpu_decorator
def generate_video_local(prompt: str) -> str:
    global _WAN_PIPE
    import torch
    from diffusers import AutoencoderKLWan, WanPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    from diffusers.utils import export_to_video

    model_id = "Wan-AI/Wan2.1-T2V-1.3B-Diffusers"
    if _WAN_PIPE is None:
        vae = AutoencoderKLWan.from_pretrained(model_id, subfolder="vae", torch_dtype=torch.float32)
        pipe = WanPipeline.from_pretrained(model_id, vae=vae, torch_dtype=torch.bfloat16)
        pipe.scheduler = UniPCMultistepScheduler.from_config(pipe.scheduler.config, flow_shift=3.0)
        _WAN_PIPE = pipe

    _WAN_PIPE.to("cuda")
    frames = _WAN_PIPE(
        prompt=prompt,
        negative_prompt=_NEG_PROMPT,
        height=480,
        width=832,
        num_frames=49,
        num_inference_steps=30,
        guidance_scale=6.0,
    ).frames[0]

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
    gr.Markdown("# 🌸 Ruka Sarashina\nTelegram bot & local Wan 2.1 Video Engine are online!")
    with gr.Row():
        p_in = gr.Textbox(label="Test Wan 2.1 T2V 1.3B", placeholder="A cinematic anime girl standing in neon rain...")
        v_out = gr.Video(label="Generated Clip")
    gr.Button("🎬 Generate").click(fn=generate_video_local, inputs=p_in, outputs=v_out)

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)