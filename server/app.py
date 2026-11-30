"""Plant map web server.

Run:  uvicorn server.app:app --host 0.0.0.0 --port 8080

Security model (see docs/DATA_SAFETY.md):
  * This server never connects to CMS, FunnelCloud or OPC. It has no
    credentials for them. Data only arrives when the bridge POSTs to /api/ingest.
  * /api/ingest only writes into this app's own SQLite file.
  * Map editing needs the admin PIN, orders need the planner (or admin) PIN.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import cad, db, planner

log = logging.getLogger("plantmap")
ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

ADMIN_PIN = os.environ.get("PLANTMAP_ADMIN_PIN", "")
PLANNER_PIN = os.environ.get("PLANTMAP_PLANNER_PIN", "")
INGEST_KEY = os.environ.get("PLANTMAP_INGEST_KEY", "")
HISTORY_INTERVAL_S = float(os.environ.get("PLANTMAP_HISTORY_INTERVAL_S", "60"))
HISTORY_RETENTION_DAYS = int(os.environ.get("PLANTMAP_HISTORY_DAYS", "400"))
MAX_UPLOAD_MB = int(os.environ.get("PLANTMAP_MAX_UPLOAD_MB", "300"))

STATUS_ALIASES = {
    "run": "running", "running": "running", "auto": "running", "automatic": "running", "producing": "running", "1": "running", "true": "running",
    "idle": "idle", "stopped": "idle", "waiting": "idle", "0": "idle", "false": "idle",
    "setup": "setup", "changeover": "setup", "mold change": "setup", "setting": "setup",
    "down": "down", "fault": "down", "alarm": "down", "error": "down", "breakdown": "down",
    "maintenance": "maintenance", "pm": "maintenance", "planned maintenance": "maintenance",
    "offline": "offline", "off": "offline", "no data": "offline",
}
ID_RE = re.compile(r"^[A-Za-z0-9_.:\- /#]{1,64}$")

@asynccontextmanager
async def lifespan(_app):
    db.get()
    if not ADMIN_PIN:
        log.warning("PLANTMAP_ADMIN_PIN not set: map editing is disabled")
    if not INGEST_KEY:
        log.warning("PLANTMAP_INGEST_KEY not set: live data ingest is disabled")
    yield


app = FastAPI(title="Plant Map", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- auth

def role_for(pin: str | None) -> str:
    if pin and ADMIN_PIN and secrets.compare_digest(pin, ADMIN_PIN):
        return "admin"
    if pin and PLANNER_PIN and secrets.compare_digest(pin, PLANNER_PIN):
        return "planner"
    return "viewer"


def need_admin(x_pin: str | None = Header(default=None)):
    if role_for(x_pin) != "admin":
        raise HTTPException(403, "Admin PIN required")


def need_planner(x_pin: str | None = Header(default=None)):
    if role_for(x_pin) not in ("admin", "planner"):
        raise HTTPException(403, "Planner PIN required")


def need_ingest(x_ingest_key: str | None = Header(default=None)):
    if not INGEST_KEY:
        raise HTTPException(503, "Ingest disabled: set PLANTMAP_INGEST_KEY on the server")
    if not x_ingest_key or not secrets.compare_digest(x_ingest_key, INGEST_KEY):
        raise HTTPException(401, "Bad ingest key")


class PinBody(BaseModel):
    pin: str


@app.post("/api/auth")
def auth(body: PinBody):
    r = role_for(body.pin)
    if r == "viewer":
        raise HTTPException(403, "Unknown PIN")
    return {"role": r}


# ---------------------------------------------------------------- layout & assets

@app.get("/api/layout")
def get_layout():
    lay = db.row("SELECT * FROM layout WHERE id=1") or {}
    if lay.get("background"):
        lay["url"] = f"/uploads/{lay['background']}"
    if lay.get("cad_file"):
        lay["hidden_layers"] = db.setting("cad_hidden_layers", [])
    return lay


def _save_layout(background: str, w: float, h: float, cad_file: str | None):
    with db.tx() as c:
        c.execute("""INSERT INTO layout(id,background,width,height,cad_file,updated) VALUES(1,?,?,?,?,?)
                     ON CONFLICT(id) DO UPDATE SET background=excluded.background, width=excluded.width,
                     height=excluded.height, cad_file=excluded.cad_file, updated=excluded.updated""",
                  (background, w, h, cad_file, iso(now_utc())))


@app.post("/api/layout/upload", dependencies=[Depends(need_admin)])
async def upload_layout(file: UploadFile = File(...)):
    name = (file.filename or "upload").lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ("dxf", "svg", "png", "jpg", "jpeg", "webp"):
        raise HTTPException(400, "Upload a DXF (export DWG to DXF first), SVG, PNG or JPG")
    stamp = now_utc().strftime("%Y%m%d%H%M%S")
    dest = db.DATA_DIR / "uploads" / f"plan-{stamp}.{ext}"
    size = 0
    with dest.open("wb") as out:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                out.close(); dest.unlink(missing_ok=True)
                raise HTTPException(413, f"File larger than {MAX_UPLOAD_MB} MB")
            out.write(chunk)

    if ext == "dxf":
        layers = cad.list_layers(dest)
        svg_name = f"plan-{stamp}.svg"
        w, h = cad.render_svg(dest, db.DATA_DIR / "uploads" / svg_name, [])
        db.set_setting("cad_hidden_layers", [])
        _save_layout(svg_name, w, h, dest.name)
        return {"background": svg_name, "width": w, "height": h, "layers": layers}

    if ext == "svg":
        w, h = cad.svg_size(dest.read_text(encoding="utf-8", errors="ignore"))
    else:
        from PIL import Image
        with Image.open(dest) as im:
            w, h = im.size
    _save_layout(dest.name, w, h, None)
    return {"background": dest.name, "width": w, "height": h, "layers": []}


@app.get("/api/layout/layers", dependencies=[Depends(need_admin)])
def cad_layers():
    lay = db.row("SELECT * FROM layout WHERE id=1")
    if not lay or not lay.get("cad_file"):
        return {"layers": [], "hidden": []}
    return {"layers": cad.list_layers(db.DATA_DIR / "uploads" / lay["cad_file"]),
            "hidden": db.setting("cad_hidden_layers", [])}


class LayersBody(BaseModel):
    hidden_layers: list[str] = []


@app.post("/api/layout/layers", dependencies=[Depends(need_admin)])
def set_cad_layers(body: LayersBody):
    """Re-render the DXF with some layers hidden. Keeps the same coordinate
    space only if hiding layers does not change the drawing extents, so pick
    layers before drawing machine outlines."""
    lay = db.row("SELECT * FROM layout WHERE id=1")
    if not lay or not lay.get("cad_file"):
        raise HTTPException(400, "No CAD file uploaded")
    stamp = now_utc().strftime("%Y%m%d%H%M%S")
    svg_name = f"plan-{stamp}.svg"
    w, h = cad.render_svg(db.DATA_DIR / "uploads" / lay["cad_file"], db.DATA_DIR / "uploads" / svg_name, body.hidden_layers)
    db.set_setting("cad_hidden_layers", body.hidden_layers)
    _save_layout(svg_name, w, h, lay["cad_file"])
    return {"background": svg_name, "width": w, "height": h}


AssetKind = Literal["machine", "storage", "resin", "dunnage", "area", "poi"]


class AssetBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: AssetKind
    subtype: str | None = Field(default=None, max_length=60)
    polygon: list[list[float]] = Field(min_length=1, max_length=2000)
    props: dict[str, Any] = {}


def _asset_out(r: dict) -> dict:
    r["polygon"] = json.loads(r["polygon"])
    r["props"] = json.loads(r["props"] or "{}")
    return r


@app.get("/api/assets")
def list_assets():
    return [_asset_out(r) for r in db.rows("SELECT * FROM assets ORDER BY kind, name")]


@app.put("/api/assets/{asset_id}", dependencies=[Depends(need_admin)])
def put_asset(asset_id: str, body: AssetBody):
    if not ID_RE.match(asset_id):
        raise HTTPException(400, "Asset id may only use letters, digits, space and - _ . : / #")
    with db.tx() as c:
        c.execute("""INSERT INTO assets(id,name,kind,subtype,polygon,props) VALUES(?,?,?,?,?,?)
                     ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind, subtype=excluded.subtype,
                     polygon=excluded.polygon, props=excluded.props""",
                  (asset_id, body.name, body.kind, body.subtype, json.dumps(body.polygon), json.dumps(body.props)))
    return _asset_out(db.row("SELECT * FROM assets WHERE id=?", (asset_id,)))


@app.delete("/api/assets/{asset_id}", dependencies=[Depends(need_admin)])
def delete_asset(asset_id: str):
    with db.tx() as c:
        c.execute("DELETE FROM assets WHERE id=?", (asset_id,))
    return {"ok": True}


# ---------------------------------------------------------------- ingest (bridge -> app only)

Scalar = str | float | int | bool | None


class Reading(BaseModel):
    asset: str = Field(max_length=64)
    metric: str = Field(max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    value: Scalar
    ts: datetime | None = None

    @field_validator("asset")
    @classmethod
    def _asset(cls, v):
        if not ID_RE.match(v):
            raise ValueError("bad asset id")
        return v

    @field_validator("value")
    @classmethod
    def _value(cls, v):
        if isinstance(v, str) and len(v) > 200:
            raise ValueError("text value too long")
        if isinstance(v, float) and (v != v or abs(v) > 1e12):
            raise ValueError("number out of range")
        return v


class InventoryItem(BaseModel):
    part: str = Field(min_length=1, max_length=64)
    location: str = Field(min_length=1, max_length=64)
    qty: float = Field(ge=0, le=1e9)


class ResinItem(BaseModel):
    resin: str = Field(min_length=1, max_length=64)
    location: str = Field(min_length=1, max_length=64)
    kg: float = Field(ge=0, le=1e8)


class IngestBody(BaseModel):
    source: str = Field(max_length=64)
    readings: list[Reading] = Field(default=[], max_length=20000)
    inventory: list[InventoryItem] | None = Field(default=None, max_length=50000)
    resin: list[ResinItem] | None = Field(default=None, max_length=5000)


_last_hist: dict[tuple[str, str], tuple[float, Any]] = {}


def _norm_status(v: Any) -> str:
    s = str(v).strip().lower()
    return STATUS_ALIASES.get(s, s or "unknown")


@app.post("/api/ingest", dependencies=[Depends(need_ingest)])
def ingest(body: IngestBody):
    now = now_utc()
    accepted = rejected = 0
    problems: list[str] = []
    with db.tx() as c:
        for r in body.readings:
            ts = r.ts.astimezone(timezone.utc) if r.ts and r.ts.tzinfo else (r.ts.replace(tzinfo=timezone.utc) if r.ts else now)
            if ts > now + timedelta(minutes=5):
                rejected += 1
                problems.append(f"{r.asset}.{r.metric}: timestamp in the future")
                continue
            val = r.value
            if r.metric == "status":
                val = _norm_status(val)
            num = float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None
            text = None if val is None else (str(val) if num is None else None)
            ts_s = iso(ts)

            prev = c.execute("SELECT value, num, ts FROM latest WHERE asset=? AND metric=?", (r.asset, r.metric)).fetchone()
            if prev and prev["ts"] > ts_s:
                # Older than what we already have: keep it for history only.
                if num is not None:
                    c.execute("INSERT INTO history(asset,metric,num,value,ts) VALUES(?,?,?,?,?)", (r.asset, r.metric, num, None, ts_s))
                accepted += 1
                continue
            c.execute("""INSERT INTO latest(asset,metric,value,num,ts) VALUES(?,?,?,?,?)
                         ON CONFLICT(asset,metric) DO UPDATE SET value=excluded.value, num=excluded.num, ts=excluded.ts""",
                      (r.asset, r.metric, text, num, ts_s))

            if r.metric == "status":
                changed = not prev or prev["value"] != text
                if changed:
                    c.execute("UPDATE status_events SET end_ts=? WHERE asset=? AND end_ts IS NULL", (ts_s, r.asset))
                    reason = c.execute("SELECT value FROM latest WHERE asset=? AND metric='down_reason'", (r.asset,)).fetchone()
                    c.execute("INSERT INTO status_events(asset,status,reason,start_ts) VALUES(?,?,?,?)",
                              (r.asset, text, reason["value"] if reason and text == "down" else None, ts_s))
            elif r.metric == "down_reason" and text:
                c.execute("UPDATE status_events SET reason=? WHERE asset=? AND end_ts IS NULL AND status='down'", (text, r.asset))

            key = (r.asset, r.metric)
            last = _last_hist.get(key)
            mono = time.monotonic()
            if num is not None:
                if not last or mono - last[0] >= HISTORY_INTERVAL_S:
                    c.execute("INSERT INTO history(asset,metric,num,value,ts) VALUES(?,?,?,?,?)", (r.asset, r.metric, num, None, ts_s))
                    _last_hist[key] = (mono, num)
            elif text is not None and (not last or last[1] != text):
                c.execute("INSERT INTO history(asset,metric,num,value,ts) VALUES(?,?,?,?,?)", (r.asset, r.metric, None, text, ts_s))
                _last_hist[key] = (mono, text)
            accepted += 1

        if body.inventory is not None:
            locs = {i.location for i in body.inventory}
            for loc in locs:
                c.execute("DELETE FROM inventory WHERE location=?", (loc,))
            for i in body.inventory:
                if i.qty > 0:
                    c.execute("""INSERT INTO inventory(part,location,qty,ts) VALUES(?,?,?,?)
                                 ON CONFLICT(part,location) DO UPDATE SET qty=qty+excluded.qty, ts=excluded.ts""",
                              (i.part, i.location, i.qty, iso(now)))
            accepted += len(body.inventory)

        if body.resin is not None:
            for loc in {i.location for i in body.resin}:
                c.execute("DELETE FROM resin_inventory WHERE location=?", (loc,))
            for i in body.resin:
                if i.kg > 0:
                    c.execute("""INSERT INTO resin_inventory(resin,location,kg,ts) VALUES(?,?,?,?)
                                 ON CONFLICT(resin,location) DO UPDATE SET kg=kg+excluded.kg, ts=excluded.ts""",
                              (i.resin, i.location, i.kg, iso(now)))
            accepted += len(body.resin)

        c.execute("INSERT INTO ingest_log(ts,source,accepted,rejected,detail) VALUES(?,?,?,?,?)",
                  (iso(now), body.source, accepted, rejected, "; ".join(problems[:20]) or None))
    _maybe_prune()
    return {"accepted": accepted, "rejected": rejected, "problems": problems[:50]}


_last_prune = 0.0


def _maybe_prune():
    global _last_prune
    if time.monotonic() - _last_prune < 3600:
        return
    _last_prune = time.monotonic()
    cutoff = iso(now_utc() - timedelta(days=HISTORY_RETENTION_DAYS))
    with db.tx() as c:
        c.execute("DELETE FROM history WHERE ts < ?", (cutoff,))
        c.execute("DELETE FROM status_events WHERE end_ts IS NOT NULL AND end_ts < ?", (cutoff,))
        c.execute("DELETE FROM ingest_log WHERE ts < ?", (iso(now_utc() - timedelta(days=14)),))


@app.get("/api/ingest/log")
def ingest_log(limit: int = 50):
    return db.rows("SELECT * FROM ingest_log ORDER BY id DESC LIMIT ?", (min(limit, 500),))


# ---------------------------------------------------------------- live & storage

def _latest_by_asset() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in db.rows("SELECT * FROM latest"):
        out.setdefault(r["asset"], {})[r["metric"]] = {"v": r["num"] if r["num"] is not None else r["value"], "ts": r["ts"]}
    return out


def _storage_summary(assets: list[dict], latest: dict) -> list[dict]:
    inv = db.rows("SELECT location, SUM(qty) AS qty FROM inventory GROUP BY location")
    inv_by = {r["location"]: r["qty"] for r in inv}
    resin_by = {r["location"]: r["kg"] for r in db.rows("SELECT location, SUM(kg) AS kg FROM resin_inventory GROUP BY location")}
    out = []
    for a in assets:
        if a["kind"] not in ("storage", "dunnage", "resin"):
            continue
        props = a["props"]
        cap = float(props.get("capacity") or 0)
        live = latest.get(a["id"], {})
        if a["kind"] == "resin":
            used = resin_by.get(a["id"], live.get("level_kg", {}).get("v") or 0)
            unit = "kg"
        else:
            used = live.get("occupied", {}).get("v")
            if used is None:
                used = inv_by.get(a["id"], 0)
            unit = props.get("unit") or "parts"
        try:
            used = float(used or 0)
        except (TypeError, ValueError):
            used = 0.0
        out.append({"id": a["id"], "name": a["name"], "kind": a["kind"], "capacity": cap, "used": used,
                    "unit": unit, "pct": round(used / cap * 100, 1) if cap else None})
    return out


@app.get("/api/live")
def live():
    assets = list_assets()
    latest = _latest_by_asset()
    last_ingest = db.row("SELECT ts, source FROM ingest_log ORDER BY id DESC LIMIT 1")
    return {
        "now": iso(now_utc()),
        "last_ingest": last_ingest,
        "latest": latest,
        "status_since": {r["asset"]: r["start_ts"] for r in db.rows("SELECT asset, start_ts FROM status_events WHERE end_ts IS NULL")},
        "storage": _storage_summary(assets, latest),
    }


@app.get("/api/inventory")
def inventory():
    return {
        "parts": db.rows("SELECT i.*, p.description, p.min_stock FROM inventory i LEFT JOIN parts p ON p.id=i.part ORDER BY part, location"),
        "resin": db.rows("SELECT * FROM resin_inventory ORDER BY resin, location"),
    }


# ---------------------------------------------------------------- history & analysis

@app.get("/api/history")
def history(asset: str, metric: str, hours: float = Query(24, gt=0, le=24 * 400), points: int = Query(240, ge=10, le=2000)):
    start = now_utc() - timedelta(hours=hours)
    bucket = max(int(hours * 3600 / points), 1)
    q = """SELECT (CAST(strftime('%s', ts) AS INTEGER) / ?) * ? AS b, AVG(num) AS avg, MIN(num) AS min, MAX(num) AS max, COUNT(*) AS n
           FROM history WHERE asset=? AND metric=? AND ts>=? AND num IS NOT NULL GROUP BY b ORDER BY b"""
    data = db.rows(q, (bucket, bucket, asset, metric, iso(start)))
    for d in data:
        d["t"] = iso(datetime.fromtimestamp(d.pop("b"), timezone.utc))
    return {"asset": asset, "metric": metric, "bucket_s": bucket, "points": data}


@app.get("/api/metrics")
def metrics(asset: str):
    return [r["metric"] for r in db.rows("SELECT DISTINCT metric FROM history WHERE asset=? AND num IS NOT NULL ORDER BY metric", (asset,))]


def _status_breakdown(asset: str, start: datetime, end: datetime) -> dict:
    evs = db.rows("""SELECT * FROM status_events WHERE asset=? AND (end_ts IS NULL OR end_ts>?) AND start_ts<=? ORDER BY start_ts""",
                  (asset, iso(start), iso(end)))
    total = (end - start).total_seconds()
    by: dict[str, float] = {}
    downs = []
    for e in evs:
        s = max(datetime.fromisoformat(e["start_ts"].replace("Z", "+00:00")), start)
        f = min(datetime.fromisoformat(e["end_ts"].replace("Z", "+00:00")) if e["end_ts"] else end, end)
        dur = max((f - s).total_seconds(), 0)
        by[e["status"]] = by.get(e["status"], 0) + dur
        if e["status"] == "down":
            downs.append({"start": e["start_ts"], "end": e["end_ts"], "reason": e["reason"], "minutes": round(dur / 60, 1)})
    reasons: dict[str, float] = {}
    for d in downs:
        reasons[d["reason"] or "Unspecified"] = reasons.get(d["reason"] or "Unspecified", 0) + d["minutes"]
    closed = [d for d in downs if d["end"]]
    return {
        "hours": round(total / 3600, 1),
        "pct": {k: round(v / total * 100, 1) for k, v in by.items()} if total else {},
        "down_events": len(downs),
        "mttr_min": round(sum(d["minutes"] for d in closed) / len(closed), 1) if closed else None,
        "mtbf_h": round(by.get("running", 0) / 3600 / len(downs), 1) if downs else None,
        "top_reasons": sorted(({"reason": k, "minutes": round(v, 1)} for k, v in reasons.items()), key=lambda x: -x["minutes"])[:6],
        "recent_downs": list(reversed(downs))[:10],
    }


@app.get("/api/assets/{asset_id}/detail")
def asset_detail(asset_id: str, hours: float = Query(24, gt=0, le=24 * 400)):
    a = db.row("SELECT * FROM assets WHERE id=?", (asset_id,))
    if not a:
        raise HTTPException(404, "Unknown asset")
    a = _asset_out(a)
    end = now_utc()
    latest = _latest_by_asset().get(asset_id, {})
    out: dict[str, Any] = {"asset": a, "latest": latest}
    if a["kind"] == "machine":
        out["breakdown"] = _status_breakdown(asset_id, end - timedelta(hours=hours), end)
        cur = latest.get("current_part", {}).get("v")
        if cur:
            out["part"] = db.row("SELECT * FROM parts WHERE id=?", (cur,))
        out["can_run"] = [p["id"] for p in db.rows("SELECT id, machines FROM parts") if asset_id in json.loads(p["machines"] or "[]")]
        out["queue"] = [j for j in build_plan_dict()["jobs"] if j["machine"] == asset_id]
    elif a["kind"] in ("storage", "dunnage"):
        out["contents"] = db.rows("""SELECT i.part, i.qty, i.ts, p.description, p.min_stock FROM inventory i
                                     LEFT JOIN parts p ON p.id=i.part WHERE location=? ORDER BY qty DESC""", (asset_id,))
    elif a["kind"] == "resin":
        out["contents"] = db.rows("SELECT resin, kg, ts FROM resin_inventory WHERE location=? ORDER BY kg DESC", (asset_id,))
    return out


# ---------------------------------------------------------------- parts, orders, planning

class PartBody(BaseModel):
    description: str | None = Field(default=None, max_length=200)
    resin: str | None = Field(default=None, max_length=64)
    part_weight_g: float = Field(default=0, ge=0, le=1e6)
    cavities: int = Field(default=1, ge=1, le=512)
    cycle_time_s: float = Field(default=30, gt=0, le=36000)
    mold: str | None = Field(default=None, max_length=64)
    min_stock: float = Field(default=0, ge=0, le=1e9)
    machines: list[str] = []


@app.get("/api/parts")
def list_parts():
    out = db.rows("SELECT * FROM parts ORDER BY id")
    for p in out:
        p["machines"] = json.loads(p["machines"] or "[]")
    return out


@app.put("/api/parts/{part_id}", dependencies=[Depends(need_planner)])
def put_part(part_id: str, body: PartBody):
    if not ID_RE.match(part_id):
        raise HTTPException(400, "Bad part id")
    with db.tx() as c:
        c.execute("""INSERT INTO parts(id,description,resin,part_weight_g,cavities,cycle_time_s,mold,min_stock,machines)
                     VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET description=excluded.description,
                     resin=excluded.resin, part_weight_g=excluded.part_weight_g, cavities=excluded.cavities,
                     cycle_time_s=excluded.cycle_time_s, mold=excluded.mold, min_stock=excluded.min_stock, machines=excluded.machines""",
                  (part_id, body.description, body.resin, body.part_weight_g, body.cavities, body.cycle_time_s,
                   body.mold, body.min_stock, json.dumps(body.machines)))
    return {"ok": True}


@app.delete("/api/parts/{part_id}", dependencies=[Depends(need_planner)])
def delete_part(part_id: str):
    with db.tx() as c:
        c.execute("DELETE FROM parts WHERE id=?", (part_id,))
    return {"ok": True}


class OrderBody(BaseModel):
    part: str = Field(min_length=1, max_length=64)
    qty: float = Field(gt=0, le=1e9)
    due: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?$")
    customer: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)


@app.get("/api/orders")
def list_orders():
    return db.rows("SELECT * FROM orders ORDER BY due, id")


@app.post("/api/orders", dependencies=[Depends(need_planner)])
def add_order(body: OrderBody):
    with db.tx() as c:
        cur = c.execute("INSERT INTO orders(part,qty,due,customer,note,created) VALUES(?,?,?,?,?,?)",
                        (body.part, body.qty, body.due, body.customer, body.note, iso(now_utc())))
    return {"id": cur.lastrowid}


@app.put("/api/orders/{order_id}", dependencies=[Depends(need_planner)])
def update_order(order_id: int, body: OrderBody):
    with db.tx() as c:
        c.execute("UPDATE orders SET part=?, qty=?, due=?, customer=?, note=? WHERE id=?",
                  (body.part, body.qty, body.due, body.customer, body.note, order_id))
    return {"ok": True}


@app.delete("/api/orders/{order_id}", dependencies=[Depends(need_planner)])
def delete_order(order_id: int):
    with db.tx() as c:
        c.execute("DELETE FROM orders WHERE id=?", (order_id,))
    return {"ok": True}


def plan_settings() -> planner.Settings:
    s = planner.Settings()
    for k, v in db.setting("planner", {}).items():
        if hasattr(s, k):
            setattr(s, k, type(getattr(s, k))(v))
    return s


@app.get("/api/settings")
def get_settings():
    return {"planner": plan_settings().__dict__}


@app.put("/api/settings", dependencies=[Depends(need_admin)])
def put_settings(body: dict):
    s = planner.Settings()
    clean = {k: type(getattr(s, k))(v) for k, v in (body.get("planner") or {}).items() if hasattr(s, k)}
    db.set_setting("planner", clean)
    return get_settings()


def build_plan_dict() -> dict:
    assets = list_assets()
    latest = _latest_by_asset()
    parts = {p["id"]: p for p in list_parts()}
    machines = {}
    for a in assets:
        if a["kind"] != "machine":
            continue
        lv = latest.get(a["id"], {})
        g = lambda k: lv.get(k, {}).get("v")
        def f(x):
            try:
                return float(x)
            except (TypeError, ValueError):
                return None
        machines[a["id"]] = planner.MachineState(
            id=a["id"], name=a["name"], status=str(g("status") or "unknown"),
            current_part=g("current_part"), current_resin=g("current_resin"),
            job_qty_remaining=f(g("job_qty_remaining")) or 0.0, actual_cycle_s=f(g("cycle_time_s")),
            changeover_min=f(a["props"].get("changeover_min")), efficiency=f(a["props"].get("efficiency")),
        )
    inv: dict[str, float] = {}
    for r in db.rows("SELECT part, SUM(qty) AS q FROM inventory GROUP BY part"):
        inv[r["part"]] = r["q"]
    resin: dict[str, float] = {}
    for r in db.rows("SELECT resin, SUM(kg) AS kg FROM resin_inventory GROUP BY resin"):
        resin[r["resin"]] = r["kg"]
    now = datetime.now().astimezone()
    p = planner.build_plan(now=now, parts=parts, orders=list_orders(), inventory=inv, machines=machines,
                           resin_on_hand=resin, storage=_storage_summary(assets, latest), s=plan_settings())
    return p.__dict__


@app.get("/api/plan")
def plan():
    return build_plan_dict()


# ---------------------------------------------------------------- static

@app.get("/uploads/{name}")
def uploads(name: str):
    if "/" in name or ".." in name:
        raise HTTPException(400)
    path = db.DATA_DIR / "uploads" / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
