"""Fake plant data for demos and for testing the map before any real system is connected."""
from __future__ import annotations

import random

from .base import Batch, Source

REASONS = ["Mold jam", "Robot fault", "Material starvation", "Heater band failure", "Hydraulic leak",
           "Quality hold", "Waiting on operator", "Chiller alarm", "Ejector pin broken"]


class SimulatorSource(Source):
    name = "simulator"

    def __init__(self, cfg):
        super().__init__(cfg)
        self.rng = random.Random(cfg.get("seed"))
        self.machines = {}
        for m in cfg["machines"]:
            self.machines[m["id"]] = {
                **m, "status": "running", "reason": None, "shots": self.rng.randint(1000, 90000),
                "good": self.rng.randint(0, 3000), "scrap": self.rng.randint(0, 60),
                "remaining": self.rng.randint(*cfg.get("job_qty_range", [300, 3000])), "hopper": self.rng.uniform(20, 120),
            }
        self.storage = {s["id"]: dict(s) for s in cfg.get("storage", [])}
        self.resin = {r["id"]: dict(r) for r in cfg.get("resin", [])}
        for m in self.machines.values():
            m["status"] = self.rng.choices(["running", "idle", "setup", "down"], [80, 8, 5, 7])[0]
            if m["status"] == "down":
                m["reason"] = self.rng.choice(REASONS)

    def _step_machine(self, m):
        r = self.rng.random()
        st = m["status"]
        if st == "running" and r < 0.004:
            m["status"], m["reason"] = "down", self.rng.choice(REASONS)
        elif st == "running" and r < 0.006:
            m["status"] = "idle"
        elif st == "down" and r < 0.02:
            m["status"], m["reason"] = "running", None
        elif st in ("idle", "setup") and r < 0.04:
            m["status"] = "running"
        if m["status"] == "running":
            expected = self.cfg.get("interval_s", 5) / m["cycle"]
            shots = int(expected) + (1 if self.rng.random() < expected % 1 else 0)
            m["shots"] += shots
            m["good"] += shots * m["cavities"]
            m["scrap"] += 1 if self.rng.random() < 0.01 else 0
            m["remaining"] = max(m["remaining"] - shots * m["cavities"], 0)
            m["hopper"] = max(m["hopper"] - shots * m["cavities"] * m["weight_g"] / 1000, 0)
            if m["hopper"] < 10:
                m["hopper"] += 60
            if m["remaining"] == 0:
                m["remaining"] = self.rng.randint(*self.cfg.get("job_qty_range", [300, 3000]))

    async def poll(self) -> Batch:
        b = Batch()
        for mid, m in self.machines.items():
            self._step_machine(m)
            running = m["status"] == "running"
            cyc = m["cycle"] * self.rng.uniform(0.98, 1.12) if running else None
            vals = {
                "status": m["status"], "down_reason": m["reason"] or "",
                "current_part": m["part"], "current_resin": m["resin"],
                "shot_count": m["shots"], "good_parts": m["good"], "scrap_parts": m["scrap"],
                "job_qty_remaining": m["remaining"], "hopper_kg": round(m["hopper"], 1),
                "oee": round(self.rng.uniform(72, 92) if running else self.rng.uniform(40, 70), 1),
                "melt_temp_c": round(m.get("melt", 230) + self.rng.gauss(0, 1.5), 1),
            }
            if cyc:
                vals["cycle_time_s"] = round(cyc, 2)
            for k, v in vals.items():
                b.readings.append({"asset": mid, "metric": k, "value": v})
        b.inventory = []
        for sid, s in self.storage.items():
            for part, qty in s["contents"].items():
                base = s.setdefault("_base", {}).setdefault(part, qty)
                step = self.rng.gauss(0, max(base * 0.002, 1)) + (base - qty) * 0.01   # small, mean-reverting
                s["contents"][part] = max(round(qty + step), 0)
                b.inventory.append({"part": part, "location": sid, "qty": s["contents"][part]})
        b.resin = []
        for rid, r in self.resin.items():
            r["kg"] = max(r["kg"] - self.rng.uniform(0, 3), 0)
            b.resin.append({"resin": r["grade"], "location": rid, "kg": round(r["kg"], 1)})
        return b
