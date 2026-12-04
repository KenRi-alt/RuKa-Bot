import sys
import runpy

if __name__ == "__main__":
    print("[RUKA] Initializing Bot Core Package...")
    try:
        runpy.run_module("RUKA", run_name="__main__")
    except Exception as e:
        print(f"[CRITICAL ERROR] Bot execution failed: {e}")
        sys.exit(1)