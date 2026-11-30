"""Start the demo plant map in your browser with one command.

    python run_demo.py              # http://localhost:8080 opens automatically
    python run_demo.py --reset      # rebuild the demo plant from scratch
    python run_demo.py --lan        # let other PCs on your network open it too
    python run_demo.py --port 9000 --no-browser

Uses its own folder (demo-data/), so it never touches real plant map data.
Press Ctrl+C to stop.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEMO_DIR = ROOT / "demo-data"
PINS = {"PLANTMAP_ADMIN_PIN": "1234", "PLANTMAP_PLANNER_PIN": "5678", "PLANTMAP_INGEST_KEY": "demo-key"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--reset", action="store_true", help="rebuild the demo plant and its 30 days of history")
    ap.add_argument("--lan", action="store_true", help="listen on all network interfaces, not just this PC")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    try:
        import fastapi, uvicorn, ezdxf, yaml, httpx  # noqa: F401
    except ImportError as e:
        sys.exit(f"Missing package ({e.name}). Run:  {sys.executable} -m pip install -r requirements.txt")

    env = {**os.environ, **PINS, "PLANTMAP_DATA": str(DEMO_DIR), "PYTHONUNBUFFERED": "1"}
    if a.reset or not (DEMO_DIR / "plantmap.db").exists():
        print("Building the demo plant (about 10 seconds)...")
        subprocess.run([sys.executable, "-m", "scripts.demo"], cwd=ROOT, env=env, check=True)

    cfg = DEMO_DIR / "bridge.demo.yaml"
    text = cfg.read_text()
    cfg.write_text("\n".join(f"plantmap_url: http://127.0.0.1:{a.port}" if l.startswith("plantmap_url:") else l for l in text.splitlines()) + "\n")

    host = "0.0.0.0" if a.lan else "127.0.0.1"
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "server.app:app", "--host", host, "--port", str(a.port), "--log-level", "warning"], cwd=ROOT, env=env)
    url = f"http://localhost:{a.port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(url + "/api/layout", timeout=1)
            break
        except Exception:
            if server.poll() is not None:
                sys.exit(f"The server stopped. Is port {a.port} already in use? Try --port 8090")
            time.sleep(0.5)
    bridge = subprocess.Popen([sys.executable, "-m", "bridge.bridge", "--config", str(cfg)], cwd=ROOT, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print(f"\n  Plant map demo running at  {url}")
    if a.lan:
        print(f"  Other PCs on your network:  http://{socket.gethostname()}:{a.port}")
    print(f"  Admin PIN {PINS['PLANTMAP_ADMIN_PIN']} (edit map)   Planner PIN {PINS['PLANTMAP_PLANNER_PIN']} (deliveries, parts)")
    print("  Live data is simulated. Press Ctrl+C to stop.\n")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        while server.poll() is None:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in (bridge, server):
            p.terminate()
        for p in (bridge, server):
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        print("Stopped.")


if __name__ == "__main__":
    main()
