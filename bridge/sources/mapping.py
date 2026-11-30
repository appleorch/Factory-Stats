"""Turn rows (from CSV, JSON APIs or SQL views) into dashboard data using a config mapping.

Two layouts are supported:

  long:  one row per value         -> columns: asset, metric, value[, ts]
  wide:  one row per machine       -> asset_field + a {metric: column} map

and two list kinds:

  inventory: part_field, location_field, qty_field
  resin:     resin_field, location_field, kg_field
"""
from __future__ import annotations

from typing import Any, Iterable

from .base import Batch, apply_map


def pluck(obj: Any, path: str | None) -> Any:
    if not path:
        return obj
    for key in path.split("."):
        if obj is None:
            return None
        obj = obj[int(key)] if isinstance(obj, list) else obj.get(key)
    return obj


def _num_or_text(v: Any) -> Any:
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    s = str(v).strip()
    try:
        return float(s) if s not in ("",) and s.lower() not in ("nan", "inf", "-inf") else (None if s == "" else s)
    except ValueError:
        return s[:200]


def rows_to_batch(rows: Iterable[dict], cfg: dict) -> Batch:
    kind = cfg.get("kind", "readings")
    b = Batch()
    rename = cfg.get("asset_rename", {})          # e.g. {"Press 7": "IMM-07"}
    value_maps = cfg.get("value_maps", {})        # {metric: {raw: mapped}}
    ts_field = cfg.get("ts_field")

    if kind == "inventory":
        b.inventory = []
        for r in rows:
            loc = rename.get(str(pluck(r, cfg.get("location_field", "location"))), str(pluck(r, cfg.get("location_field", "location"))))
            qty = _num_or_text(pluck(r, cfg.get("qty_field", "qty")))
            if isinstance(qty, (int, float)):
                b.inventory.append({"part": str(pluck(r, cfg.get("part_field", "part"))), "location": loc, "qty": max(float(qty), 0)})
        return b

    if kind == "resin":
        b.resin = []
        for r in rows:
            loc = rename.get(str(pluck(r, cfg.get("location_field", "location"))), str(pluck(r, cfg.get("location_field", "location"))))
            kg = _num_or_text(pluck(r, cfg.get("kg_field", "kg")))
            if isinstance(kg, (int, float)):
                b.resin.append({"resin": str(pluck(r, cfg.get("resin_field", "resin"))), "location": loc, "kg": max(float(kg), 0)})
        return b

    layout = cfg.get("layout", "wide")
    for r in rows:
        ts = pluck(r, ts_field) if ts_field else None
        if layout == "long":
            asset = str(pluck(r, cfg.get("asset_field", "asset")))
            metric = str(pluck(r, cfg.get("metric_field", "metric")))
            pairs = [(metric, pluck(r, cfg.get("value_field", "value")))]
        else:
            asset = str(pluck(r, cfg["asset_field"]))
            pairs = [(m, pluck(r, col)) for m, col in cfg["metrics"].items()]
        asset = rename.get(asset, asset)
        for metric, raw in pairs:
            v = apply_map(raw, value_maps.get(metric))
            reading = {"asset": asset, "metric": metric, "value": _num_or_text(v) if metric not in ("status",) else (None if v is None else str(v))}
            if ts:
                reading["ts"] = str(ts)
            b.readings.append(reading)
    return b
