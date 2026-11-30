"""Production planning check.

Given open orders (part, qty, required delivery date), on-hand inventory, the
machines that can run each part, cycle times, cavities and changeover times, it
builds a simple forward schedule and reports concerns:

  LATE          projected finish is after the required time
  AT_RISK       finishes on time but with less slack than the buffer
  NO_MACHINE    no machine is set up as able to run the part
  MACHINE_DOWN  work is scheduled on a machine that is down right now
  RESIN_SHORT   scheduled work needs more resin than is on hand
  RESIN_CHANGE  next job needs a different resin than the one loaded
  LOW_STOCK     on-hand stock of a part is below its minimum
  BELOW_MIN_AFTER  stock drops below minimum once planned deliveries ship
  STORAGE_FULL  a storage area is at or above the fill warning level

This is a planning aid, not a finite-capacity scheduler: it is greedy (orders
in due-date order, each to the capable machine that finishes it soonest) and it
does not model labor, mold availability conflicts or maintenance windows.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class Settings:
    default_changeover_min: float = 90.0
    default_efficiency: float = 0.85      # share of theoretical output actually achieved
    hours_per_day: float = 24.0           # production hours per calendar day
    at_risk_buffer_h: float = 24.0
    ship_cutoff_hour: int = 6             # parts must be done by this hour on the due date
    resin_scrap_pct: float = 3.0
    storage_warn_pct: float = 90.0


@dataclass
class MachineState:
    id: str
    name: str
    status: str = "unknown"
    current_part: str | None = None
    current_resin: str | None = None
    job_qty_remaining: float = 0.0
    actual_cycle_s: float | None = None
    changeover_min: float | None = None
    efficiency: float | None = None


@dataclass
class Plan:
    generated: str
    jobs: list[dict] = field(default_factory=list)
    orders: list[dict] = field(default_factory=list)
    concerns: list[dict] = field(default_factory=list)
    resin_demand: list[dict] = field(default_factory=list)
    machine_free_at: dict = field(default_factory=dict)


def parse_due(due: str, cutoff_hour: int, tz) -> datetime:
    if "T" in due or " " in due.strip():
        d = datetime.fromisoformat(due.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=tz)
    d = datetime.fromisoformat(due)
    return d.replace(hour=cutoff_hour, tzinfo=tz)


def run_time_s(qty: float, cavities: int, cycle_s: float, eff: float, hours_per_day: float) -> float:
    shots = math.ceil(max(qty, 0) / max(cavities, 1))
    seconds = shots * cycle_s / max(eff, 0.05)
    return seconds * 24.0 / max(min(hours_per_day, 24.0), 1.0)


def build_plan(*, now: datetime, parts: dict[str, dict], orders: list[dict],
               inventory: dict[str, float], machines: dict[str, MachineState],
               resin_on_hand: dict[str, float], storage: list[dict],
               s: Settings) -> Plan:
    tz = now.tzinfo
    plan = Plan(generated=now.isoformat(timespec="seconds"))
    add = plan.concerns.append

    avail: dict[str, datetime] = {}
    last_part: dict[str, str | None] = {}
    first_resin_needed: dict[str, tuple[str, datetime, str]] = {}

    for m in machines.values():
        start = now
        p = parts.get(m.current_part or "")
        if p and m.job_qty_remaining > 0 and m.status in ("running", "idle", "setup"):
            cyc = max(p["cycle_time_s"] or 30, m.actual_cycle_s or 0)
            eff = m.efficiency or s.default_efficiency
            start = now + timedelta(seconds=run_time_s(m.job_qty_remaining, p["cavities"] or 1, cyc, eff, s.hours_per_day))
            plan.jobs.append({
                "machine": m.id, "part": m.current_part, "qty": m.job_qty_remaining, "order": None,
                "start": now.isoformat(timespec="minutes"), "end": start.isoformat(timespec="minutes"),
                "changeover_min": 0, "current": True,
            })
        avail[m.id] = start
        last_part[m.id] = m.current_part

    stock = dict(inventory)
    resin_need: dict[str, float] = {}

    for o in sorted(orders, key=lambda o: o["due"]):
        part_id = o["part"]
        p = parts.get(part_id)
        due = parse_due(o["due"], s.ship_cutoff_hour, tz)
        res = {"id": o["id"], "part": part_id, "qty": o["qty"], "due": due.isoformat(timespec="minutes"),
               "customer": o.get("customer"), "from_stock": 0, "to_make": 0, "machine": None,
               "finish": None, "slack_h": None, "state": "ok"}
        plan.orders.append(res)
        if p is None:
            res["state"] = "unknown_part"
            add({"level": "critical", "code": "NO_PART", "order": o["id"], "part": part_id,
                 "message": f"Order #{o['id']}: part {part_id} is not in the parts list, cannot plan it."})
            continue

        take = min(max(stock.get(part_id, 0), 0), o["qty"])
        stock[part_id] = stock.get(part_id, 0) - take
        net = o["qty"] - take
        res["from_stock"], res["to_make"] = take, net
        if net <= 0:
            res["finish"] = now.isoformat(timespec="minutes")
            res["slack_h"] = round((due - now).total_seconds() / 3600, 1)
            continue

        capable = [mid for mid in p["machines"] if mid in machines]
        if not capable:
            res["state"] = "no_machine"
            add({"level": "critical", "code": "NO_MACHINE", "order": o["id"], "part": part_id,
                 "message": f"Order #{o['id']}: no machine is configured to run {part_id}."})
            continue

        best = None
        for mid in capable:
            m = machines[mid]
            co_min = 0.0 if last_part[mid] == part_id else (m.changeover_min if m.changeover_min is not None else s.default_changeover_min)
            cyc = p["cycle_time_s"] or 30
            if m.current_part == part_id and m.actual_cycle_s:
                cyc = max(cyc, m.actual_cycle_s)
            eff = m.efficiency or s.default_efficiency
            start = avail[mid] + timedelta(minutes=co_min)
            finish = start + timedelta(seconds=run_time_s(net, p["cavities"] or 1, cyc, eff, s.hours_per_day))
            down = m.status in ("down", "offline", "maintenance")
            key = (down, finish)  # prefer machines that are up
            if best is None or key < best[0]:
                best = (key, mid, avail[mid], co_min, finish)

        _, mid, start, co_min, finish = best
        m = machines[mid]
        avail[mid] = finish
        if mid not in first_resin_needed and p.get("resin"):
            first_resin_needed[mid] = (p["resin"], start, part_id)
        last_part[mid] = part_id
        plan.jobs.append({"machine": mid, "part": part_id, "qty": net, "order": o["id"],
                          "start": start.isoformat(timespec="minutes"), "end": finish.isoformat(timespec="minutes"),
                          "changeover_min": co_min, "current": False})
        slack_h = (due - finish).total_seconds() / 3600
        res.update(machine=mid, finish=finish.isoformat(timespec="minutes"), slack_h=round(slack_h, 1))

        if slack_h < 0:
            res["state"] = "late"
            add({"level": "critical", "code": "LATE", "order": o["id"], "part": part_id, "machine": mid,
                 "message": f"Order #{o['id']} ({o['qty']:g} x {part_id}) projected {abs(slack_h):.1f} h late on {m.name}."})
        elif slack_h < s.at_risk_buffer_h:
            res["state"] = "at_risk"
            add({"level": "warning", "code": "AT_RISK", "order": o["id"], "part": part_id, "machine": mid,
                 "message": f"Order #{o['id']} ({part_id}) has only {slack_h:.1f} h of slack on {m.name}."})
        if m.status in ("down", "offline", "maintenance"):
            add({"level": "serious", "code": "MACHINE_DOWN", "order": o["id"], "machine": mid,
                 "message": f"Order #{o['id']} is planned on {m.name}, which is {m.status} now. Plan assumes it restarts immediately."})

        if p.get("resin") and p.get("part_weight_g"):
            kg = net * p["part_weight_g"] / 1000 * (1 + s.resin_scrap_pct / 100)
            resin_need[p["resin"]] = resin_need.get(p["resin"], 0) + kg

    for mid, (resin, start, part_id) in first_resin_needed.items():
        m = machines[mid]
        if m.current_resin and m.current_resin != resin:
            add({"level": "info", "code": "RESIN_CHANGE", "machine": mid, "part": part_id,
                 "message": f"{m.name} has {m.current_resin} loaded; {part_id} needs {resin} by {start:%a %d %b %H:%M}."})

    for resin, kg in sorted(resin_need.items()):
        have = resin_on_hand.get(resin, 0.0)
        plan.resin_demand.append({"resin": resin, "need_kg": round(kg, 1), "on_hand_kg": round(have, 1)})
        if kg > have:
            add({"level": "serious", "code": "RESIN_SHORT", "resin": resin,
                 "message": f"Planned work needs {kg:,.0f} kg of {resin}; {have:,.0f} kg on hand (short {kg - have:,.0f} kg)."})

    for part_id, p in parts.items():
        mn = p.get("min_stock") or 0
        if mn <= 0:
            continue
        on_hand = inventory.get(part_id, 0)
        projected = stock.get(part_id, 0)
        if on_hand < mn:
            add({"level": "warning", "code": "LOW_STOCK", "part": part_id,
                 "message": f"{part_id} is low: {on_hand:,.0f} on hand, minimum is {mn:,.0f}."})
        elif projected < mn:
            add({"level": "info", "code": "BELOW_MIN_AFTER", "part": part_id,
                 "message": f"{part_id}: after planned deliveries only {max(projected, 0):,.0f} remain from stock (minimum {mn:,.0f}). Consider a replenishment run."})

    for st in storage:
        cap = st.get("capacity") or 0
        if cap > 0 and st["used"] / cap * 100 >= s.storage_warn_pct:
            add({"level": "warning", "code": "STORAGE_FULL", "location": st["id"],
                 "message": f"{st['name']} is {st['used'] / cap * 100:.0f}% full ({st['used']:,.0f} of {cap:,.0f})."})

    order_rank = {"critical": 0, "serious": 1, "warning": 2, "info": 3}
    plan.concerns.sort(key=lambda c: order_rank.get(c["level"], 9))
    plan.machine_free_at = {k: v.isoformat(timespec="minutes") for k, v in avail.items()}
    return plan
