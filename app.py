import os
import time
import runpy
import threading
import traceback
import gradio as gr

# Bypass Hugging Face ZeroGPU check if active
try:
    import spaces

    @spaces.GPU
    def _gpu_check():
        return True

    _gpu_check()
except Exception:
    pass

# Direct internal port for Ruka web endpoints
os.environ["PORT"] = "8765"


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
    gr.Markdown("# 🌸 Ruka Sarashina\nTelegram bot is online and running in the background!")

demo.launch(server_name="0.0.0.0", server_port=7860, ssr_mode=False)