"""Plant data bridge: reads from plant systems, pushes a copy to the plant map.

    python -m bridge.bridge --config bridge/config.yaml --dry-run --once   # print what would be sent
    python -m bridge.bridge --config bridge/config.yaml                    # run continuously

Data flows ONE way:   OPC / CMS / FunnelCloud  --(read)-->  bridge  --(HTTPS POST)-->  plant map

The bridge is the only component that holds credentials for plant systems, and
every source is read-only. The plant map server has no way to reach back
through the bridge: the bridge opens no listening ports and accepts no commands.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
from collections import deque
from pathlib import Path

import httpx
import yaml

from .sources.base import Batch

log = logging.getLogger("bridge")

SOURCE_TYPES = {
    "opcua": "bridge.sources.opcua_source:OpcUaSource",
    "files": "bridge.sources.files_source:FilesSource",
    "http": "bridge.sources.http_source:HttpSource",
    "sql": "bridge.sources.sql_source:SqlSource",
    "simulator": "bridge.sources.simulator:SimulatorSource",
}


def load_source(cfg):
    mod_name, cls_name = SOURCE_TYPES[cfg["type"]].split(":")
    mod = __import__(mod_name, fromlist=[cls_name])
    return getattr(mod, cls_name)(cfg)


def to_payload(source_name: str, b: Batch) -> dict:
    p: dict = {"source": source_name[:64], "readings": b.readings}
    if b.inventory is not None:
        p["inventory"] = b.inventory
    if b.resin is not None:
        p["resin"] = b.resin
    return p


async def run(cfg: dict, dry_run: bool, once: bool):
    sources = [load_source(s) for s in cfg["sources"] if s.get("enabled", True)]
    interval = float(cfg.get("interval_s", 5))
    target = cfg.get("plantmap_url", "http://localhost:8080").rstrip("/") + "/api/ingest"
    key = os.environ.get(cfg.get("ingest_key_env", "PLANTMAP_INGEST_KEY"), "")
    if not dry_run and not key:
        sys.exit("Set the ingest key environment variable (PLANTMAP_INGEST_KEY) before running.")
    backlog: deque[dict] = deque(maxlen=int(cfg.get("max_backlog", 720)))
    client = httpx.AsyncClient(timeout=15, verify=cfg.get("verify_tls", True))
    stop = asyncio.Event()
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    except (NotImplementedError, RuntimeError):
        pass

    try:
        while not stop.is_set():
            started = time.monotonic()
            for src in sources:
                try:
                    batch = await asyncio.wait_for(src.poll(), timeout=float(cfg.get("source_timeout_s", 30)))
                except Exception as e:
                    log.warning("source %s failed: %s", src.name, e)
                    continue
                if batch.readings or batch.inventory is not None or batch.resin is not None:
                    backlog.append(to_payload(src.name, batch))

            if dry_run:
                for p in backlog:
                    print(json.dumps(p, indent=1, default=str)[:20000])
                backlog.clear()
            else:
                while backlog:
                    try:
                        r = await client.post(target, json=backlog[0], headers={"X-Ingest-Key": key})
                    except httpx.HTTPError as e:
                        log.warning("plant map unreachable (%s); %d batches buffered", e, len(backlog))
                        break
                    if r.status_code == 200:
                        res = r.json()
                        if res.get("rejected"):
                            log.warning("plant map rejected %d values: %s", res["rejected"], res.get("problems"))
                        backlog.popleft()
                    elif r.status_code in (400, 422):
                        log.error("plant map refused a batch (fix the mapping): %s", r.text[:500])
                        backlog.popleft()
                    else:
                        log.warning("plant map returned %s; will retry", r.status_code)
                        break
            if once:
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(interval - (time.monotonic() - started), 0.5))
            except asyncio.TimeoutError:
                pass
    finally:
        for s in sources:
            await s.close()
        await client.aclose()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="bridge/config.yaml")
    ap.add_argument("--dry-run", action="store_true", help="print payloads instead of sending them")
    ap.add_argument("--once", action="store_true", help="poll once and exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = yaml.safe_load(Path(a.config).read_text())
    asyncio.run(run(cfg, a.dry_run, a.once))


if __name__ == "__main__":
    main()
