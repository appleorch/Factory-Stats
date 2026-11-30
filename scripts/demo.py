"""Build a demo plant: a generated DXF floor plan, outlines, parts, orders and 30 days of history.

Normally started by run_demo.py, which uses the demo-data/ folder.
It refuses to wipe a data folder that is not named like "demo".
"""
from __future__ import annotations

import json
import math
import random
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from server import cad, db

RNG = random.Random(7)
PARTS = [
    # id, description, resin, weight g, cavities, cycle s, min stock
    ("P-1001", "Door bezel LH", "PP-H110", 142, 2, 38, 2000),
    ("P-1002", "Door bezel RH", "PP-H110", 142, 2, 38, 2000),
    ("P-1010", "Console bin", "ABS-750", 310, 1, 52, 1500),
    ("P-1011", "Console lid", "ABS-750", 188, 1, 44, 1500),
    ("P-1020", "Air duct bracket", "PA66-GF30", 64, 4, 31, 8000),
    ("P-1021", "Fan shroud", "PA66-GF30", 520, 1, 61, 800),
    ("P-1030", "Fluid reservoir", "HDPE-5502", 410, 1, 47, 1200),
    ("P-1031", "Reservoir cap", "HDPE-5502", 22, 8, 18, 10000),
    ("P-1040", "Trim clip", "PP-H110", 4, 16, 14, 15000),
    ("P-1041", "Wire harness clip", "PA66-GF30", 6, 16, 16, 12000),
]
RESINS = {"PP-H110": 230, "ABS-750": 240, "PA66-GF30": 285, "HDPE-5502": 215}


def make_dxf(path: Path):
    import ezdxf
    doc = ezdxf.new("R2018", setup=True)
    for name, color in [("WALLS", 7), ("COLUMNS", 8), ("MACHINES", 4), ("RACKING", 3), ("TEXT", 2), ("DIMS", 1), ("SILOS", 5), ("DOORS", 6)]:
        doc.layers.add(name, color=color)
    msp = doc.modelspace()
    rect = lambda x0, y0, x1, y1, layer: msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": layer})
    rect(0, 0, 180, 90, "WALLS")
    rect(0.4, 0.4, 179.6, 89.6, "WALLS")
    for x0, y0, x1, y1 in [(5, 5, 40, 25), (45, 5, 75, 25), (80, 5, 105, 25), (110, 5, 175, 25)]:
        rect(x0, y0, x1, y1, "WALLS")
    msp.add_line((107.5, 30), (107.5, 88), dxfattribs={"layer": "WALLS"})
    for x in range(15, 180, 15):
        for y in (30, 60, 89):
            rect(x - .4, y - .4, x + .4, y + .4, "COLUMNS")
    for i in range(6):
        for y in (70, 40):
            x = 10 + i * 16
            rect(x, y, x + 13, y + 9, "MACHINES")
            rect(x + 9, y + 2, x + 12, y + 7, "MACHINES")  # clamp unit
            msp.add_text(f"IMM {i + 1 + (0 if y == 70 else 6)}", height=1.2, dxfattribs={"layer": "TEXT"}).set_placement((x + 1, y + 10))
    for i in range(4):
        x = 115 + i * 13
        rect(x, 40, x + 7, 80, "RACKING")
        for y in range(40, 80, 4):
            msp.add_line((x, y), (x + 7, y), dxfattribs={"layer": "RACKING"})
    for cx in (12, 22, 32):
        msp.add_circle((cx, 15), 4, dxfattribs={"layer": "SILOS"})
    for x in range(115, 175, 12):
        rect(x, 0, x + 8, 1.5, "DOORS")
    msp.add_line((0, -4), (180, -4), dxfattribs={"layer": "DIMS"})
    msp.add_text("180 000", height=1.5, dxfattribs={"layer": "DIMS"}).set_placement((88, -6))
    doc.saveas(path)
    return (0, -6, 180, 90)  # drawing extents incl. the dimension line


def main():
    data = db.DATA_DIR
    if data.exists():
        # Never wipe real data: only folders named like "demo-data" may be rebuilt.
        if "demo" not in data.name.lower() and "--force" not in sys.argv:
            sys.exit(f"Refusing to wipe {data}. Point PLANTMAP_DATA at a demo folder (run_demo.py does this) or pass --force.")
        shutil.rmtree(data)
    db._conn = None
    db.get()
    up = data / "uploads"
    dxf = up / "demo-plant.dxf"
    ext = make_dxf(dxf)
    w, h = cad.render_svg(dxf, up / "demo-plant.svg", [])
    minx, miny, maxx, maxy = ext
    T = lambda x, y: [round((x - minx) / (maxx - minx) * w, 1), round((maxy - y) / (maxy - miny) * h, 1)]
    R = lambda x0, y0, x1, y1: [T(x0, y0), T(x1, y0), T(x1, y1), T(x0, y1)]
    octo = lambda cx, cy, r: [T(cx + r * math.cos(a * math.pi / 4 + math.pi / 8), cy + r * math.sin(a * math.pi / 4 + math.pi / 8)) for a in range(8)]
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with db.tx() as c:
        c.execute("INSERT INTO layout(id,background,width,height,cad_file,updated) VALUES(1,?,?,?,?,?)",
                  ("demo-plant.svg", w, h, dxf.name, now.isoformat()))

    assets = []
    tons = [110, 110, 220, 220, 350, 350, 450, 450, 650, 650, 900, 1100]
    for i in range(12):
        x = 10 + (i % 6) * 16
        y = 70 if i < 6 else 40
        assets.append((f"IMM-{i + 1:02d}", f"Press {i + 1} ({tons[i]} t)", "machine", "IMM", R(x, y, x + 13, y + 9),
                       {"short": str(i + 1), "tonnage": tons[i], "changeover_min": 60 if tons[i] < 400 else 120}))
    for i, cap in enumerate([12000, 12000, 30000, 30000]):
        x = 115 + i * 13
        assets.append((f"RACK-{chr(65 + i)}", f"Rack {chr(65 + i)}", "storage", "rack", R(x, 40, x + 7, 80),
                       {"short": chr(65 + i), "capacity": cap, "unit": "parts"}))
    assets += [
        ("DUN-1", "Dunnage returns", "dunnage", "returnable totes", R(165, 62, 175, 80), {"capacity": 400, "unit": "totes"}),
        ("DUN-2", "Empty gaylords", "dunnage", "gaylords", R(165, 40, 175, 58), {"capacity": 150, "unit": "gaylords"}),
        ("SILO-1", "Silo 1", "resin", "silo", octo(12, 15, 4), {"short": "S1", "capacity": 20000}),
        ("SILO-2", "Silo 2", "resin", "silo", octo(22, 15, 4), {"short": "S2", "capacity": 20000}),
        ("SILO-3", "Silo 3", "resin", "silo", octo(32, 15, 4), {"short": "S3", "capacity": 20000}),
        ("GAYLORD", "Resin gaylord area", "resin", "gaylords", R(6, 30, 30, 36), {"capacity": 12000}),
        ("A-MOLD", "Molding hall", "area", "Production", R(2, 30, 106, 88), {"notes": "PPE: safety glasses and steel toes required past the yellow line."}),
        ("A-WH", "Warehouse", "area", "Logistics", R(109, 30, 178, 88), {"notes": "Forklift traffic. Stay in the walkways."}),
        ("A-SHIP", "Shipping docks", "area", "Logistics", R(110, 5, 175, 25), {"notes": "Docks 1 to 5. Shipping office at dock 1."}),
        ("A-MAINT", "Maintenance shop", "area", "Maintenance", R(45, 5, 75, 25), {"notes": "Tool crib and mold repair. Radio channel 3.", "contact": "Maintenance lead, ext. 214"}),
        ("A-OFF", "Offices and break room", "area", "Office", R(80, 5, 105, 25), {"notes": "Engineering, quality, HR, break room and lockers."}),
        ("A-RESIN", "Resin room", "area", "Materials", R(5, 5, 40, 25), {"notes": "Silos and dryer bank."}),
        ("POI-WC", "Restrooms", "poi", "restroom", [T(92, 28)], {}),
        ("POI-AID", "First aid and AED", "poi", "first aid", [T(60, 28)], {}),
        ("POI-EXIT-W", "Emergency exit (west)", "poi", "exit", [T(1.5, 55)], {}),
        ("POI-EXIT-E", "Emergency exit (east)", "poi", "exit", [T(178.5, 15)], {}),
        ("POI-ENTRY", "Main entrance / visitor sign in", "poi", "entrance", [T(92, 1.5)], {}),
    ]
    with db.tx() as c:
        for a in assets:
            c.execute("INSERT INTO assets(id,name,kind,subtype,polygon,props) VALUES(?,?,?,?,?,?)",
                      (a[0], a[1], a[2], a[3], json.dumps(a[4]), json.dumps(a[5])))

    # Which presses can run which parts (by size)
    can = {
        "P-1001": ["IMM-05", "IMM-06", "IMM-07"], "P-1002": ["IMM-05", "IMM-06", "IMM-07"],
        "P-1010": ["IMM-09", "IMM-10"], "P-1011": ["IMM-07", "IMM-08", "IMM-09"],
        "P-1020": ["IMM-03", "IMM-04"], "P-1021": ["IMM-11", "IMM-12"],
        "P-1030": ["IMM-08", "IMM-10", "IMM-11"], "P-1031": ["IMM-01", "IMM-02"],
        "P-1040": ["IMM-01", "IMM-02", "IMM-03"], "P-1041": ["IMM-02", "IMM-03", "IMM-04"],
    }
    running = {"IMM-01": "P-1031", "IMM-02": "P-1040", "IMM-03": "P-1020", "IMM-04": "P-1041", "IMM-05": "P-1001",
               "IMM-06": "P-1002", "IMM-07": "P-1011", "IMM-08": "P-1030", "IMM-09": "P-1010", "IMM-10": "P-1030",
               "IMM-11": "P-1021", "IMM-12": "P-1021"}
    pmap = {p[0]: p for p in PARTS}
    with db.tx() as c:
        for p in PARTS:
            c.execute("INSERT INTO parts(id,description,resin,part_weight_g,cavities,cycle_time_s,mold,min_stock,machines) VALUES(?,?,?,?,?,?,?,?,?)",
                      (p[0], p[1], p[2], p[3], p[4], p[5], "M-" + p[0][2:], p[6], json.dumps(can[p[0]])))
        today = datetime.now().date()
        for part, qty, days, cust in [("P-1001", 6000, 2, "OEM A"), ("P-1002", 5000, 3, "OEM A"), ("P-1010", 2400, 2, "OEM B"),
                                      ("P-1021", 1400, 3, "OEM C"), ("P-1031", 30000, 4, "Tier 1 D"), ("P-1040", 60000, 5, "OEM A"),
                                      ("P-1020", 20000, 6, "OEM C"), ("P-1011", 3000, 7, "OEM B"), ("P-1030", 5000, 8, "Tier 1 D"),
                                      ("P-1041", 70000, 9, "OEM C"), ("P-1001", 8000, 10, "OEM A"), ("P-1021", 1800, 12, "OEM C")]:
            c.execute("INSERT INTO orders(part,qty,due,customer,created) VALUES(?,?,?,?,?)",
                      (part, qty, (today + timedelta(days=days)).isoformat(), cust, now.isoformat()))

    # 30 days of history so the engineering trends have something to show
    reasons = ["Mold jam", "Robot fault", "Material starvation", "Heater band failure", "Hydraulic leak", "Quality hold", "Chiller alarm"]
    start = now - timedelta(days=30)
    hist, events = [], []
    for i in range(12):
        mid = f"IMM-{i + 1:02d}"
        part = pmap[running[mid]]
        t = start
        flaky = 1.8 if mid in ("IMM-07", "IMM-11") else 1.0
        while t < now - timedelta(hours=1):
            st = RNG.choices(["running", "down", "setup", "idle"], [0, 6 * flaky, 2, 2])[0] if events and events[-1][1] == "running" else "running"
            dur = {"running": RNG.expovariate(1 / (7 * 3600 / flaky)), "down": RNG.expovariate(1 / 2400), "setup": RNG.uniform(3600, 7200), "idle": RNG.uniform(600, 2400)}[st]
            end = min(t + timedelta(seconds=dur), now - timedelta(minutes=30))
            events.append((mid, st, RNG.choice(reasons) if st == "down" else None, t.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")))
            t = end
        t = start
        drift = 0.0
        while t < now:
            drift += RNG.gauss(0, 0.004)
            drift = max(min(drift, 0.12), -0.02)
            ts = t.strftime("%Y-%m-%dT%H:%M:%SZ")
            hist += [(mid, "cycle_time_s", round(part[5] * (1.02 + drift + RNG.gauss(0, 0.01)), 2), ts),
                     (mid, "oee", round(min(max(RNG.gauss(82 - drift * 100, 5), 30), 98), 1), ts),
                     (mid, "melt_temp_c", round(RESINS[part[2]] + RNG.gauss(0, 1.8), 1), ts),
                     (mid, "hopper_kg", round(RNG.uniform(15, 120), 1), ts)]
            t += timedelta(minutes=15)
    with db.tx() as c:
        c.executemany("INSERT INTO status_events(asset,status,reason,start_ts,end_ts) VALUES(?,?,?,?,?)", events)
        c.executemany("INSERT INTO history(asset,metric,num,value,ts) VALUES(?,?,?,NULL,?)", hist)

    # Simulator config that matches the demo ids
    sim = {
        "plantmap_url": "http://localhost:8080", "interval_s": 5,
        "sources": [{
            "type": "simulator", "name": "demo-sim", "seed": 3, "interval_s": 5,
            "machines": [{"id": mid, "part": pid, "resin": pmap[pid][2], "cycle": pmap[pid][5], "cavities": pmap[pid][4],
                          "weight_g": pmap[pid][3], "melt": RESINS[pmap[pid][2]]} for mid, pid in running.items()],
            "storage": [
                {"id": "RACK-A", "contents": {"P-1001": 3800, "P-1002": 4100, "P-1040": 2600}},
                {"id": "RACK-B", "contents": {"P-1010": 900, "P-1011": 2200, "P-1030": 6500, "P-1031": 1100}},
                {"id": "RACK-C", "contents": {"P-1040": 18000, "P-1041": 9000}},
                {"id": "RACK-D", "contents": {"P-1020": 14000, "P-1021": 650, "P-1031": 12500}},
                {"id": "DUN-1", "contents": {"Tote-24x15": 310}},
                {"id": "DUN-2", "contents": {"Gaylord-48": 41}},
            ],
            "resin": [
                {"id": "SILO-1", "grade": "PP-H110", "kg": 14200}, {"id": "SILO-2", "grade": "HDPE-5502", "kg": 3100},
                {"id": "SILO-3", "grade": "PA66-GF30", "kg": 9800}, {"id": "GAYLORD", "grade": "ABS-750", "kg": 2700},
            ],
        }],
    }
    (data / "bridge.demo.yaml").write_text(yaml.safe_dump(sim, sort_keys=False))
    print(f"Demo plant written to {data}. Simulator config: {data / 'bridge.demo.yaml'}")


if __name__ == "__main__":
    main()
