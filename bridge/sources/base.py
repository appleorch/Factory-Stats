"""Common types for bridge sources.

Every source is READ-ONLY by construction: a source only has a `poll()` method
that returns data. There is no code path in the bridge that writes, acknowledges,
or calls methods on CMS, FunnelCloud or the OPC server.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Batch:
    readings: list[dict] = field(default_factory=list)     # {"asset","metric","value","ts"?}
    inventory: list[dict] | None = None                   # {"part","location","qty"}
    resin: list[dict] | None = None                       # {"resin","location","kg"}

    def merge(self, other: "Batch") -> None:
        self.readings.extend(other.readings)
        if other.inventory is not None:
            self.inventory = (self.inventory or []) + other.inventory
        if other.resin is not None:
            self.resin = (self.resin or []) + other.resin


class Source:
    name: str = "source"

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.name = cfg.get("name", self.name)

    async def poll(self) -> Batch:  # pragma: no cover - interface
        raise NotImplementedError

    async def close(self) -> None:
        pass


def apply_map(value: Any, mapping: dict | None) -> Any:
    """Translate raw values (e.g. OPC status codes 0/1/2) to dashboard values."""
    if not mapping:
        return value
    key = str(value).strip()
    return mapping.get(key, mapping.get(key.lower(), value))
