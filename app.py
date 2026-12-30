import os
import gc
import sys
import glob
import time
import runpy
import shutil
import ctypes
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
_VID_ENABLED = True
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
        return spaces.GPU(duration=180)(fn)
    return fn


def _hf_model_cache_dir() -> str:
    try:
        from huggingface_hub.constants import HF_HUB_CACHE
        base = HF_HUB_CACHE
    except Exception:
        base = os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub")
    return os.path.join(base, "models--" + _MODEL_ID.replace("/", "--"))


def _dir_size_mb(path: str) -> float:
    if not os.path.isdir(path):
        return 0.0
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            fp = os.path.join(root, name)
            try:
                if not os.path.islink(fp):
                    total += os.path.getsize(fp)
            except OSError:
                pass
    return total / (1024 * 1024)


def _trim_memory():
    gc.collect()
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None:
        try:
            if torch_mod.cuda.is_available():
                torch_mod.cuda.empty_cache()
                if hasattr(torch_mod.cuda, "ipc_collect"):
                    torch_mod.cuda.ipc_collect()
        except Exception:
            pass
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _cleanup_vid_tmp() -> int:
    tmp_dir = tempfile.gettempdir()
    removed = 0
    for pat in ("ruka_chunk_*.mp4", "ruka_last_*.png", "ruka_vid_*.mp4", "ruka_i2v_*.jpg", "ruka_t2v_*.jpg", "ruka_list_*.txt"):
        for fp in glob.glob(os.path.join(tmp_dir, pat)):
            try:
                os.remove(fp)
                removed += 1
            except OSError:
                pass
    return removed


def set_video_enabled(enabled: bool) -> bool:
    global _VID_ENABLED
    _VID_ENABLED = bool(enabled)
    builtins.RUKA_VID_ENABLED = _VID_ENABLED
    return _VID_ENABLED


def unload_video_local(clear_disk: bool = False) -> dict:
    """Pauses /vid, frees pipeline references, temp files, GC/glibc heap, and optional HF disk cache."""
    global _WAN_I2V, _CURRENT_SHIFT, _WEIGHTS_READY
    set_video_enabled(False)

    had_pipe = _WAN_I2V is not None
    _WAN_I2V = None
    _CURRENT_SHIFT = None

    tmp_removed = _cleanup_vid_tmp()
    freed_disk_mb = 0.0
    if clear_disk:
        cdir = _hf_model_cache_dir()
        if os.path.isdir(cdir):
            freed_disk_mb = _dir_size_mb(cdir)
            try:
                shutil.rmtree(cdir, ignore_errors=True)
            except Exception:
                pass
        _WEIGHTS_READY = False

    _trim_memory()
    return {
        "enabled": _VID_ENABLED,
        "unloaded_pipe": had_pipe,
        "tmp_removed": tmp_removed,
        "freed_disk_gb": round(freed_disk_mb / 1024, 2),
        "cache_disk_gb": round(_dir_size_mb(_hf_model_cache_dir()) / 1024, 2),
        "torch_loaded": "torch" in sys.modules,
        "diffusers_loaded": "diffusers" in sys.modules,
    }


def video_status_local() -> dict:
    return {
        "enabled": bool(_VID_ENABLED and getattr(builtins, "RUKA_VID_ENABLED", True)),
        "pipe_loaded": _WAN_I2V is not None,
        "weights_ready": _WEIGHTS_READY,
        "cache_disk_gb": round(_dir_size_mb(_hf_model_cache_dir()) / 1024, 2),
        "torch_loaded": "torch" in sys.modules,
        "diffusers_loaded": "diffusers" in sys.modules,
    }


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
def _run_5s_i2v_gpu(image_path: str, prompt: str, quality: str = "480p", save_last_png: bool = False) -> str:
    """Renders ONE 5s chunk in its own ZeroGPU timer so 10s/15s never abort."""
    global _WAN_I2V, _CURRENT_SHIFT
    try:
        if not _VID_ENABLED or not getattr(builtins, "RUKA_VID_ENABLED", True):
            return "ERR:Paused: Video engine is temporarily disabled by owner (/vidon to resume)."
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
        raw_img = load_image(image_path).convert("RGB")
        w, h = _fit_dims(raw_img.width, raw_img.height, quality, mod_val=mod_val)
        img = ImageOps.fit(raw_img, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.35))
        up_size = _even_scale_1080(w, h) if quality == "1080p" else None

        call_params = inspect.signature(_WAN_I2V.__call__).parameters
        extra_kw = {"guidance_scale_2": 1.0} if "guidance_scale_2" in call_params else {}

        print(f"[VID] MoE-I2V 5s • {w}x{h} • {steps} steps • shift={shift}", flush=True)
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

        last_png = ""
        if save_last_png:
            fd_i, last_png = tempfile.mkstemp(suffix=".png", prefix="ruka_last_")
            os.close(fd_i)
            raw_pil[-1].save(last_png, format="PNG")

        out_pil = [im.resize(up_size, Image.Resampling.LANCZOS) for im in raw_pil] if up_size else raw_pil
        fd_v, mp4_p = tempfile.mkstemp(suffix=".mp4", prefix="ruka_chunk_")
        os.close(fd_v)
        export_to_video(out_pil, mp4_p, fps=16)

        _trim_memory()
        return f"{mp4_p}|{last_png}" if save_last_png else mp4_p
    except Exception as e:
        traceback.print_exc()
        return f"ERR:{type(e).__name__}: {e}"


def generate_video_local(prompt: str, quality: str = "480p", image_path: str | None = None, duration: int = 5) -> str:
    """Pre-caches weights on CPU and runs each 5s chunk in its own ZeroGPU call."""
    if not _VID_ENABLED or not getattr(builtins, "RUKA_VID_ENABLED", True):
        return "ERR:Paused: Video engine is temporarily disabled by owner (/vidon to resume)."
    try:
        _ensure_weights_cached()
    except Exception as e:
        traceback.print_exc()
        return f"ERR:DownloadError: {e}"

    chunks = max(1, min(3, int(duration) // 5))
    mp4_parts: list[str] = []
    temp_imgs: list[str] = []
    cur_img_path = image_path

    try:
        for idx in range(chunks):
            if not _VID_ENABLED or not getattr(builtins, "RUKA_VID_ENABLED", True):
                return "ERR:Paused: Video engine was killed by owner."
            need_last = idx + 1 < chunks
            print(f"[VID] Dispatching chunk {idx + 1}/{chunks} ({quality})...", flush=True)
            res = _run_5s_i2v_gpu(cur_img_path, prompt, quality, need_last)
            if not res or (isinstance(res, str) and res.startswith("ERR:")):
                return res or "ERR:RuntimeError: Empty GPU result"

            if need_last and "|" in res:
                mp4_p, last_png = res.split("|", 1)
                mp4_parts.append(mp4_p)
                if last_png:
                    temp_imgs.append(last_png)
                    cur_img_path = last_png
            else:
                mp4_parts.append(res)

        if len(mp4_parts) == 1:
            return mp4_parts[0]

        merged = _concat_mp4s(mp4_parts)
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
        if len(mp4_parts) > 1:
            for p in mp4_parts:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass


builtins.RUKA_VID_ENABLED = _VID_ENABLED
builtins.RUKA_SET_VIDEO_ENABLED = set_video_enabled
builtins.RUKA_UNLOAD_VIDEO = unload_video_local
builtins.RUKA_VIDEO_STATUS = video_status_local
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
            btn = gr.Button("🎬 Generate 5s")
        v_out = gr.Video(label="Generated Clip")
    btn.click(fn=_run_5s_i2v_gpu, inputs=[im_in, p_in, q_in], outputs=v_out)

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)