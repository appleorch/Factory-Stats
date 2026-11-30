"""Read-only HTTP source (for FunnelCloud or any system with a REST API).

Only HTTP GET is implemented, and the method is not configurable. Use an API
token that the vendor issues with read-only scope.
"""
from __future__ import annotations

import os

import httpx

from .base import Batch, Source
from .mapping import pluck, rows_to_batch


class HttpSource(Source):
    name = "http"

    def __init__(self, cfg):
        super().__init__(cfg)
        headers = {}
        if cfg.get("token_env"):
            headers[cfg.get("token_header", "Authorization")] = cfg.get("token_prefix", "Bearer ") + os.environ[cfg["token_env"]]
        self.client = httpx.AsyncClient(headers=headers, timeout=cfg.get("timeout_s", 15), verify=cfg.get("verify_tls", True))

    async def poll(self) -> Batch:
        r = await self.client.get(self.cfg["url"], params=self.cfg.get("params"))
        r.raise_for_status()
        rows = pluck(r.json(), self.cfg.get("items_path")) or []
        return rows_to_batch(rows, self.cfg)

    async def close(self):
        await self.client.aclose()
