"""Read-only OPC UA source.

Safety:
  * Only reads the node ids listed in the config (an allowlist). It never
    browses for, writes to, or calls methods on the server.
  * The code only uses `Client.get_node()` and `Client.read_values()`.
    `tests/test_bridge_readonly.py` fails if any write/call API appears in
    the bridge source code.
  * The real guarantee should come from the OPC server itself: create a
    dedicated OPC user for the bridge whose role is read-only (no Write,
    no Call, no HistoryUpdate). Then even a bug cannot change anything.
"""
from __future__ import annotations

import logging
import os

from .base import Batch, Source, apply_map

log = logging.getLogger("bridge.opcua")


class OpcUaSource(Source):
    name = "opcua"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.client = None
        self.nodes = None
        self.tags = cfg["tags"]

    async def _connect(self):
        from asyncua import Client

        client = Client(url=self.cfg["endpoint"], timeout=self.cfg.get("timeout_s", 10))
        if self.cfg.get("username_env"):
            client.set_user(os.environ[self.cfg["username_env"]])
            client.set_password(os.environ.get(self.cfg.get("password_env", ""), ""))
        if self.cfg.get("security"):
            await client.set_security_string(self.cfg["security"])
        await client.connect()
        self.client = client
        self.nodes = [client.get_node(t["node"]) for t in self.tags]
        log.info("connected to %s, %d tags", self.cfg["endpoint"], len(self.nodes))

    async def poll(self) -> Batch:
        if self.client is None:
            await self._connect()
        try:
            values = await self.client.read_values(self.nodes)
        except Exception:
            await self.close()
            raise
        b = Batch()
        for tag, v in zip(self.tags, values):
            v = apply_map(v, tag.get("map"))
            if isinstance(v, (int, float)) and "scale" in tag:
                v = v * tag["scale"]
            b.readings.append({"asset": tag["asset"], "metric": tag["metric"],
                               "value": v if isinstance(v, (int, float, bool, str)) or v is None else str(v)})
        return b

    async def close(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
