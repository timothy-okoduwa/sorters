import os
import subprocess
import sys

import uvicorn
from app.main import app as fastapi_app

try:
    import spaces

    @spaces.GPU
    def _hf_zero_gpu_hook(text: str = "") -> str:
        """Satisfy Hugging Face ZeroGPU startup check."""
        return text

    print("[startup] spaces imported and @spaces.GPU registered", flush=True)
except Exception as exc:
    print(f"[startup] spaces not active: {exc}", flush=True)
    _hf_zero_gpu_hook = None


def ensure_browser() -> None:
    """Ensure a Chromium binary is available (system chromium or Playwright)."""
    for candidate in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"):
        if os.path.exists(candidate):
            os.environ.setdefault("CHROMIUM_EXECUTABLE_PATH", candidate)
            print(f"[startup] using system chromium at {candidate}", flush=True)
            return

    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False)


def build_app():
    try:
        import gradio as gr

        with gr.Blocks() as demo:
            gr.Markdown("Lead Mail Sorter API is running at `/`")
            if _hf_zero_gpu_hook is not None:
                inp = gr.Textbox(visible=False)
                out = gr.Textbox(visible=False)
                btn = gr.Button(visible=False)
                btn.click(_hf_zero_gpu_hook, inputs=inp, outputs=out)

        return gr.mount_gradio_app(fastapi_app, demo, path="/gradio")
    except Exception as exc:
        print(f"[startup] gradio mount skipped: {exc}", flush=True)
        return fastapi_app


if __name__ == "__main__":
    ensure_browser()
    port = int(os.environ.get("PORT", "7860"))
    app = build_app()
    uvicorn.run(app, host="0.0.0.0", port=port)
