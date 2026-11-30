# Plant Map

A touchscreen plant map for the shop floor TV. It shows a live status board, machine history, storage and resin levels, and a delivery planning check.

- **Maintenance:** every machine is colored by live status. Down machines pulse. The side panel lists what's down, why, and for how long.
- **Engineering:** tap a machine to see availability, MTTR, MTBF, top downtime reasons and trend charts (cycle time, OEE, temperatures and so on) over 8 hours to 90 days.
- **New people:** wayfinding mode and search ("restroom", "maintenance", "Press 7", or a part number) zoom to the spot.
- **Materials and production:** storage fill on the map, parts on hand against minimum stock, resin by grade, and which resin is loaded in each press.
- **Planning:** enter required delivery dates. It checks every order against stock, cycle times, cavities, changeovers and what each press is running now, then flags late or at-risk orders, resin shortages, needed resin changes, low stock and full storage.

![Plant overview](docs/screenshots/overview.png)

```
plant systems --(read only)--> bridge/ --(HTTPS, one way)--> server/ --> TV + browsers
```

**Read [docs/DATA_SAFETY.md](docs/DATA_SAFETY.md) before connecting real systems.**

## Try the demo

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m scripts.demo                               # fake plant: generated DXF, 12 presses, 30 days of history

export PLANTMAP_ADMIN_PIN=1234 PLANTMAP_PLANNER_PIN=5678 PLANTMAP_INGEST_KEY=demo-key
uvicorn server.app:app --host 0.0.0.0 --port 8080 &
python -m bridge.bridge --config data/bridge.demo.yaml   # simulated live data
```

Open http://localhost:8080. Sign in with the admin PIN to edit the map, or with the planner PIN to manage deliveries and parts.

## Setting up your plant

1. **Floor plan.** Sign in as admin and choose **Upload plan**. DXF works best. AutoCAD DWG has to be exported first (SAVEAS > DXF), or converted with the free ODA File Converter. SVG, PNG and JPG also work. After a DXF upload, use **CAD layers** to hide dimensions, text, hatching and furniture. This makes the plan cleaner, and big plans draw much faster on the TV. Pick layers *before* you draw outlines.
2. **Outlines.** Use **Draw outline** (tap each corner, then Finish) or **Draw rectangle** (tap two corners) around every press, rack, dunnage area, silo, gaylord area and department. A single tap and Finish makes a point of interest (restroom, exit, first aid). Give each item an **ID that matches what the data feed sends**, such as `IMM-07` or `RACK-A`. Storage areas need a **capacity**. Presses can have a changeover time and efficiency.
3. **Parts master** (Planning tab): cycle time, cavities, part weight, resin, minimum stock, and which presses can run each part.
4. **Bridge.** Copy `bridge/config.example.yaml` to `bridge/config.yaml`, map your OPC tags, CMS exports or views, and FunnelCloud fields, then run it with `--dry-run --once` until the output looks right.

## Running for real

- **Server:** run `uvicorn server.app:app --host 0.0.0.0 --port 8080` as a service (NSSM on Windows, systemd on Linux), behind your normal HTTPS reverse proxy. Data lives in `data/`, so back that folder up.
- **TV:** use any mini PC or the TV's browser in kiosk mode, for example `chrome --kiosk http://plantmap:8080`. After 3 minutes without a touch, the screen goes back to the plant overview.
- **Settings** (environment variables):

| Variable | Purpose |
|---|---|
| `PLANTMAP_ADMIN_PIN` | Map editing, CAD upload, settings |
| `PLANTMAP_PLANNER_PIN` | Deliveries and parts master |
| `PLANTMAP_INGEST_KEY` | Shared secret the bridge sends. Ingest is off when this is unset |
| `PLANTMAP_DATA` | Data folder (default `./data`) |
| `PLANTMAP_HISTORY_INTERVAL_S` | How often numeric values are written to history (default 60 s) |
| `PLANTMAP_HISTORY_DAYS` | History retention (default 400 days) |
| `PLANTMAP_MAX_UPLOAD_MB` | Largest CAD upload (default 300 MB) |

- **Planner settings** (`PUT /api/settings` with the admin PIN): default changeover minutes, efficiency, production hours per day, at-risk buffer hours, the ship cutoff hour on the due date, resin scrap %, and the storage warning %.

## How the planning check works

For each order, earliest due date first:

1. Take what's already on hand.
2. Put the remaining quantity on whichever capable press finishes it soonest. It prefers presses that are up, and it accounts for the job each press is on now.
3. Add the changeover time whenever the press switches parts.

Run time is `ceil(qty / cavities) * cycle time / efficiency`. When a press is already running the part, the live cycle time is used if it's slower than standard. This is a fast early-warning check, not a full scheduler: it doesn't model labor, mold conflicts or planned maintenance windows.

## Project layout

```
server/      FastAPI app, SQLite storage, planner, DXF to SVG conversion
web/         touchscreen front end (plain HTML/JS, no internet needed)
bridge/      read-only data collector: OPC UA, CSV/JSON drop folder, HTTP GET, SQL (read-only), simulator
scripts/     demo data generator
tests/       planner, API and bridge read-only guard tests (pytest)
docs/        data safety design
```
