import os
import time
import runpy
import threading
import gradio as gr

os.environ["PORT"] = "8765"


def _run_ruka():
    while True:
        try:
            runpy.run_module("RUKA", run_name="__main__")
        except Exception as e:
            print(f"[RUKA] Restarting after error: {e}", flush=True)
            time.sleep(5)


threading.Thread(target=_run_ruka, daemon=True).start()

with gr.Blocks(title="Ruka Sarashina") as demo:
    gr.Markdown("# 🌸 Ruka Sarashina\nTelegram bot is running in the background!")

demo.launch(server_name="0.0.0.0", server_port=7860)