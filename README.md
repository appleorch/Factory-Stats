# Plant Map

An interactive plant map for management and engineering, used from office PCs and tablets in a normal web browser. It shows live machine status, machine history, storage and resin levels, and a delivery planning check. Nothing to install on users' PCs.

- **Maintenance:** every machine is colored by live status. Down machines pulse. The side panel lists what's down, why, and for how long.
- **Engineering:** tap a machine to see availability, MTTR, MTBF, top downtime reasons and trend charts (cycle time, OEE, temperatures and so on) over 8 hours to 90 days.
- **New people:** wayfinding mode and search ("restroom", "maintenance", "Press 7", or a part number) zoom to the spot.
- **Materials and production:** storage fill on the map, parts on hand against minimum stock, resin by grade, and which resin is loaded in each press.
- **Planning:** enter required delivery dates. It checks every order against stock, cycle times, cavities, changeovers and what each press is running now, then flags late or at-risk orders, resin shortages, needed resin changes, low stock and full storage.

![Plant overview](docs/screenshots/overview.png)

```
plant systems --(read only)--> bridge/ --(HTTPS, one way)--> server/ --> office browsers
```

**Read [docs/DATA_SAFETY.md](docs/DATA_SAFETY.md) before connecting real systems.**

## Try it in your browser

Pick whichever is easiest:

**A. On your own PC (Windows).** Install Python 3.10 or newer from python.org (tick "Add python.exe to PATH"). Download this repository (green **Code** button > **Download ZIP**), unzip it and double-click **`run_demo.bat`**. The first run takes a minute to set up. Then the map opens at http://localhost:8080.

**B. On your own PC (Mac or Linux).** Run `./run_demo.sh` in the project folder.

**C. Nothing installed, in the cloud.** On the repository page on GitHub, choose **Code > Codespaces > Create codespace on main**. After a couple of minutes, the demo starts by itself and the map opens in a new browser tab. If it doesn't, open the **Ports** tab and click the globe icon next to port 8080. Codespaces is free for a limited number of hours a month on personal GitHub accounts. Stop the codespace when you're done.

In every case:

- **Admin PIN `1234`:** edit the map and upload CAD.
- **Planner PIN `5678`:** deliveries and the parts master.
- Live data is simulated.
- The demo keeps its data in `demo-data/`, separate from real data.
- `python run_demo.py --reset` rebuilds the demo plant.
- `--lan` lets coworkers open it from their PCs at `http://<your-pc-name>:8080`.

Links are shareable. For example, `http://localhost:8080/#IMM-07` opens with Press 7 selected.

## Setting up your plant

1. **Floor plan.** Sign in as admin and choose **Upload plan**. DXF works best. AutoCAD DWG has to be exported first (SAVEAS > DXF), or converted with the free ODA File Converter. SVG, PNG and JPG also work. After a DXF upload, use **CAD layers** to hide dimensions, text, hatching and furniture. This makes the plan cleaner, and big plans draw much faster. Pick layers *before* you draw outlines.
2. **Outlines.** Use **Draw outline** (click each corner, then Finish) or **Draw rectangle** (click two corners) around every press, rack, dunnage area, silo, gaylord area and department. A single click and Finish makes a point of interest (restroom, exit, first aid). Give each item an **ID that matches what the data feed sends**, such as `IMM-07` or `RACK-A`. Storage areas need a **capacity**. Presses can have a changeover time and efficiency.
3. **Parts master** (Planning tab): cycle time, cavities, part weight, resin, minimum stock, and which presses can run each part.
4. **Bridge.** Copy `bridge/config.example.yaml` to `bridge/config.yaml`, map your OPC tags, CMS exports or views, and FunnelCloud fields, then run it with `--dry-run --once` until the output looks right.

## Running for real

- **Server:** run `uvicorn server.app:app --host 0.0.0.0 --port 8080` as a service (NSSM on Windows, systemd on Linux), behind your normal HTTPS reverse proxy. Data lives in `data/`, so back that folder up.
- **Users:** anyone on the office network opens `http://plantmap:8080`, or whatever name IT gives the server, in Chrome or Edge. Bookmark links to specific machines, such as `/#IMM-07`.
- **Optional wall display:** if you later want it on a screen in an office or meeting room, open `http://plantmap:8080/?kiosk`. In kiosk mode, the page returns to the plant overview after 3 idle minutes.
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
web/         browser front end (plain HTML/JS, works with mouse or touch, no internet needed)
bridge/      read-only data collector: OPC UA, CSV/JSON drop folder, HTTP GET, SQL (read-only), simulator
scripts/     demo data generator
run_demo.*   one-command demo launchers
.devcontainer/  GitHub Codespaces setup
tests/       planner, API and bridge read-only guard tests (pytest)
docs/        data safety design
```
