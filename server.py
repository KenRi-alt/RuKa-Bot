import sys
import runpy
import traceback

if __name__ == "__main__":
    print("[RUKA] Initializing Bot Core Package...")
    try:
        runpy.run_module("RUKA", run_name="__main__")
    except Exception as e:
        traceback.print_exc()
        print(f"[CRITICAL ERROR] Bot execution failed: {e}")
        sys.exit(1)