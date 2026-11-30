from datetime import datetime, timedelta, timezone

from server.planner import MachineState, Settings, build_plan, run_time_s

NOW = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
PART = {"id": "P1", "resin": "PP", "part_weight_g": 100, "cavities": 2, "cycle_time_s": 30, "min_stock": 0, "machines": ["M1"]}


def plan(orders, inventory=None, machines=None, resin=None, parts=None, storage=None, **settings):
    return build_plan(
        now=NOW, parts=parts or {"P1": PART}, orders=orders, inventory=inventory or {},
        machines=machines or {"M1": MachineState(id="M1", name="Press 1", status="running")},
        resin_on_hand=resin if resin is not None else {"PP": 1e6}, storage=storage or [], s=Settings(**settings),
    )


def order(id, qty, days, part="P1"):
    return {"id": id, "part": part, "qty": qty, "due": (NOW + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M"), "customer": None}


def codes(p):
    return {c["code"] for c in p.concerns}


def test_run_time():
    # 1000 parts / 2 cavities = 500 shots * 30 s / 0.5 efficiency = 30000 s
    assert run_time_s(1000, 2, 30, 0.5, 24) == 30000
    # 12 production hours per day doubles calendar time
    assert run_time_s(1000, 2, 30, 0.5, 12) == 60000


def test_on_time_order():
    p = plan([order(1, 1000, 3)], default_changeover_min=0, default_efficiency=1)
    assert p.orders[0]["state"] == "ok"
    assert "LATE" not in codes(p)


def test_late_order_flagged():
    # 100k parts at 2 cav, 30 s = 1.5M s = 17 days, due in 2 days
    p = plan([order(1, 100_000, 2)])
    assert p.orders[0]["state"] == "late"
    assert "LATE" in codes(p)


def test_changeover_counted():
    m = MachineState(id="M1", name="Press 1", status="running", current_part="OTHER")
    a = plan([order(1, 100, 5)], machines={"M1": m}, default_changeover_min=120, default_efficiency=1)
    job = [j for j in a.jobs if j["order"] == 1][0]
    assert job["changeover_min"] == 120
    m2 = MachineState(id="M1", name="Press 1", status="running", current_part="P1")
    b = plan([order(1, 100, 5)], machines={"M1": m2}, default_changeover_min=120)
    assert [j for j in b.jobs if j["order"] == 1][0]["changeover_min"] == 0


def test_stock_covers_order():
    p = plan([order(1, 500, 1)], inventory={"P1": 800})
    assert p.orders[0]["to_make"] == 0 and p.orders[0]["from_stock"] == 500


def test_no_machine_and_unknown_part():
    part = dict(PART, machines=[])
    p = plan([order(1, 10, 3), order(2, 10, 3, part="NOPE")], parts={"P1": part})
    assert {"NO_MACHINE", "NO_PART"} <= codes(p)


def test_resin_short_and_low_stock_and_storage():
    part = dict(PART, min_stock=500)
    p = plan([order(1, 10_000, 30)], parts={"P1": part}, inventory={"P1": 100}, resin={"PP": 50},
             storage=[{"id": "R1", "name": "Rack 1", "capacity": 100, "used": 95}])
    assert {"RESIN_SHORT", "LOW_STOCK", "STORAGE_FULL"} <= codes(p)


def test_prefers_running_machine_over_down():
    part = dict(PART, machines=["M1", "M2"])
    ms = {"M1": MachineState(id="M1", name="A", status="down"), "M2": MachineState(id="M2", name="B", status="running")}
    p = plan([order(1, 100, 5)], parts={"P1": part}, machines=ms)
    assert p.orders[0]["machine"] == "M2"
