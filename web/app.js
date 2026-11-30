/* Plant Map front end. Plain JS, no build step, no external requests. */
(() => {
"use strict";

// ------------------------------------------------------------------ constants
const STATUS = {
  running:     { label: "Running",     color: "var(--good)",     hex: "#0aac23", icon: "▶" },
  idle:        { label: "Idle",        color: "var(--warning)",  hex: "#fbb315", icon: "❚❚" },
  setup:       { label: "Setup / changeover", color: "var(--setup)", hex: "#6f8dff", icon: "⚙" },
  down:        { label: "Down",        color: "var(--critical)", hex: "#dc3c3d", icon: "✖" },
  maintenance: { label: "Maintenance", color: "var(--serious)",  hex: "#f18a59", icon: "⚒" },
  offline:     { label: "No data",     color: "var(--offline)",  hex: "#6b7280", icon: "○" },
};
const KIND_LABEL = { machine: "Machine", storage: "Part storage", dunnage: "Dunnage", resin: "Resin storage", area: "Area / department", poi: "Point of interest" };
const KIND_TINT = { storage: "#3d6fd1", dunnage: "#8a6fd1", resin: "#2fa3a3", area: "#5b6170", poi: "#c9ccd3", machine: "#6b7280" };
const POI_GLYPH = { restroom: "WC", "first aid": "+", exit: "EXIT", entrance: "IN", aed: "AED", "fire extinguisher": "FE", eyewash: "EW", "muster point": "MP" };
const STALE_S = 180;           // a machine with no status update for this long shows as "No data"
const LIVE_MS = 5000, PLAN_MS = 60000, IDLE_RESET_MS = 180000;
const METRIC_LABEL = {
  cycle_time_s: ["Cycle time", "s"], shot_count: ["Shot count", ""], good_parts: ["Good parts", ""], scrap_parts: ["Scrap parts", ""],
  oee: ["OEE", "%"], hopper_kg: ["Hopper level", "kg"], job_qty_remaining: ["Job qty remaining", ""], level_kg: ["Level", "kg"],
  occupied: ["Occupied", ""], melt_temp_c: ["Melt temperature", "°C"], mold_temp_c: ["Mold temperature", "°C"],
  injection_pressure_bar: ["Injection pressure", "bar"], cushion_mm: ["Cushion", "mm"],
};

// ------------------------------------------------------------------ state
const S = {
  layout: null, assets: [], byId: {}, live: { latest: {}, storage: [], status_since: {} }, plan: null, parts: [], orders: [],
  selected: null, mode: "status", role: "viewer", pin: null, vb: null, hours: 24, metric: null,
  drawing: null, editHandles: null, lastTouch: Date.now(),
};
const $ = id => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (v, d = 0) => v == null || v === "" || isNaN(v) ? "–" : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: 0 });
const svgEl = (tag, attrs = {}, parent) => { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); if (parent) parent.appendChild(n); return n; };

try { S.pin = sessionStorage.getItem("plantmap.pin"); S.role = sessionStorage.getItem("plantmap.role") || "viewer"; } catch (e) {}

async function api(path, { method = "GET", body, form } = {}) {
  const headers = {};
  if (S.pin) headers["X-Pin"] = S.pin;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const r = await fetch(path, { method, headers, body: payload });
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch (e) {}
    throw new Error(msg);
  }
  return r.json();
}
function toast(msg, ms = 3000) { const t = $("toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast._t); toast._t = setTimeout(() => t.hidden = true, ms); }
const ago = iso => {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  return `${Math.floor(s / 86400)} d ${Math.round((s % 86400) / 3600)} h`;
};
const val = (id, metric) => S.live.latest[id]?.[metric]?.v;

function machineStatus(id) {
  const st = S.live.latest[id]?.status;
  if (!st) return "offline";
  if ((Date.now() - new Date(st.ts).getTime()) / 1000 > STALE_S) return "offline";
  return STATUS[st.v] ? st.v : "offline";
}

// ------------------------------------------------------------------ map geometry
const svg = $("map");
function bbox(poly) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [x, y] of poly) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 };
}
function centroid(poly) {
  if (poly.length < 3) return bbox(poly);
  let a = 0, cx = 0, cy = 0;
  for (let i = 0; i < poly.length; i++) {
    const [x0, y0] = poly[i], [x1, y1] = poly[(i + 1) % poly.length];
    const f = x0 * y1 - x1 * y0; a += f; cx += (x0 + x1) * f; cy += (y0 + y1) * f;
  }
  if (Math.abs(a) < 1e-9) return bbox(poly);
  return { cx: cx / (3 * a), cy: cy / (3 * a) };
}
function worldExtent() {
  if (S.layout?.width) return { x: 0, y: 0, w: S.layout.width, h: S.layout.height };
  const pts = S.assets.flatMap(a => a.polygon);
  if (!pts.length) return { x: 0, y: 0, w: 1000, h: 600 };
  const b = bbox(pts); return { x: b.x - 20, y: b.y - 20, w: b.w + 40, h: b.h + 40 };
}
function setViewBox(vb) { S.vb = vb; svg.setAttribute("viewBox", `${vb.x} ${vb.y} ${vb.w} ${vb.h}`); updateLabelSizes(); }
function fit() {
  const e = worldExtent(), r = svg.getBoundingClientRect();
  const aspect = r.width / Math.max(r.height, 1);
  let w = e.w * 1.04, h = e.h * 1.04;
  if (w / h > aspect) h = w / aspect; else w = h * aspect;
  setViewBox({ x: e.x + e.w / 2 - w / 2, y: e.y + e.h / 2 - h / 2, w, h });
}
function zoomAt(factor, cx, cy) {
  const vb = S.vb, e = worldExtent();
  const minW = e.w / 60, maxW = e.w * 3;
  const w = Math.min(maxW, Math.max(minW, vb.w * factor)), k = w / vb.w;
  setViewBox({ x: cx - (cx - vb.x) * k, y: cy - (cy - vb.y) * k, w, h: vb.h * k });
}
function toWorld(clientX, clientY) {
  const p = svg.createSVGPoint(); p.x = clientX; p.y = clientY;
  const q = p.matrixTransform(svg.getScreenCTM().inverse()); return [q.x, q.y];
}
function zoomTo(asset) {
  const b = bbox(asset.polygon), r = svg.getBoundingClientRect(), e = worldExtent();
  let w = Math.max(b.w * 5, e.w / (asset.kind === "poi" ? 3 : 6)), h = w * r.height / r.width;
  if (b.h * 4 > h) { h = b.h * 4; w = h * r.width / r.height; }
  setViewBox({ x: b.cx - w / 2, y: b.cy - h / 2, w, h });
}

// ------------------------------------------------------------------ map rendering
function renderBackground() {
  const g = $("bgLayer"); g.innerHTML = "";
  if (S.layout?.url) svgEl("image", { href: S.layout.url, x: 0, y: 0, width: S.layout.width, height: S.layout.height, preserveAspectRatio: "none", opacity: .9 }, g);
  $("mapEmpty").hidden = !!(S.layout?.url || S.assets.length);
}

function fillFor(a) {
  if (S.mode === "status") {
    if (a.kind === "machine") { const st = machineStatus(a.id); return { fill: STATUS[st].hex, op: .85, stroke: STATUS[st].hex, cls: "st-" + st }; }
    if (a.kind === "area") return { fill: KIND_TINT.area, op: .12, stroke: "#8a8f9a" };
    return { fill: KIND_TINT[a.kind], op: .3, stroke: KIND_TINT[a.kind] };
  }
  if (S.mode === "storage") {
    const s = S.live.storage.find(x => x.id === a.id);
    if (s && s.pct != null) {
      const t = Math.min(s.pct, 100) / 100;
      const light = [174, 205, 255], dark = [22, 70, 180];           // one hue, light = empty, dark = full
      const c = light.map((v, i) => Math.round(v + (dark[i] - v) * t));
      return { fill: `rgb(${c})`, op: .9, stroke: s.pct >= 90 ? "#dc3c3d" : `rgb(${c})` };
    }
    return { fill: "#4a4d55", op: a.kind === "area" ? .08 : .35, stroke: "#5a5e68" };
  }
  return { fill: KIND_TINT[a.kind], op: a.kind === "area" ? .15 : a.kind === "poi" ? .9 : .4, stroke: KIND_TINT[a.kind] };
}

function renderAssets() {
  const g = $("assetLayer"), lg = $("labelLayer");
  g.innerHTML = ""; lg.innerHTML = "";
  const order = { area: 0, dunnage: 1, storage: 2, resin: 3, machine: 4, poi: 5 };
  for (const a of [...S.assets].sort((x, y) => order[x.kind] - order[y.kind])) {
    const f = fillFor(a);
    let shape;
    if (a.kind === "poi" && a.polygon.length === 1) {
      shape = svgEl("circle", { cx: a.polygon[0][0], cy: a.polygon[0][1], r: 1, class: "asset poi" }, g);
      const gl = svgEl("text", { x: a.polygon[0][0], y: a.polygon[0][1], class: "poi-glyph" }, lg);
      gl.textContent = POI_GLYPH[(a.subtype || "").toLowerCase()] || "i";
      f.fill = a.subtype === "exit" ? "#0aac23" : a.subtype === "first aid" ? "#dc3c3d" : "#4c8dff"; f.op = 1; f.stroke = "#fff";
    } else {
      shape = svgEl("polygon", { points: a.polygon.map(p => p.join(",")).join(" "), class: "asset " + (f.cls || "") }, g);
    }
    shape.dataset.id = a.id;
    shape.setAttribute("fill", f.fill); shape.setAttribute("fill-opacity", f.op); shape.setAttribute("stroke", f.stroke);
    if (S.selected === a.id) shape.classList.add("selected");
    const c = a.polygon.length >= 3 ? centroid(a.polygon) : bbox(a.polygon);
    const b = bbox(a.polygon);
    const t = svgEl("text", { x: c.cx, y: c.cy, class: "asset-label" }, lg);
    t.dataset.size = Math.max(Math.min(b.w, b.h * 2.2), 1);
    t.dataset.kind = a.kind;
    if (a.kind === "area") { t.dataset.top = b.y; t.setAttribute("x", b.cx); }
    if (a.kind === "poi") { t.dataset.below = b.y; t.dataset.size = 400; if (S.mode !== "wayfinding") t.dataset.hide = 1; }
    t.textContent = a.props.short || a.name;
    if (S.mode === "storage") {
      const s = S.live.storage.find(x => x.id === a.id);
      if (s && s.pct != null) { const sub = svgEl("tspan", { x: c.cx, dy: "1.2em", class: "asset-sub" }, t); sub.textContent = `${Math.round(s.pct)}%`; }
    } else if (S.mode === "status" && a.kind === "machine") {
      const part = val(a.id, "current_part");
      if (part) { const sub = svgEl("tspan", { x: c.cx, dy: "1.2em", class: "asset-sub" }, t); sub.textContent = part; }
    }
  }
  updateLabelSizes();
  renderEditHandles();
}

function updateLabelSizes() {
  if (!S.vb) return;
  const r = svg.getBoundingClientRect(), upp = S.vb.w / Math.max(r.width, 1); // world units per screen px
  for (const t of $("labelLayer").querySelectorAll(".asset-label")) {
    const size = +t.dataset.size;
    let fs = Math.min(size / Math.max(t.textContent.length * 0.45, 3), 18 * upp);
    if (fs < 9 * upp) fs = t.dataset.kind === "area" || S.mode === "wayfinding" ? 11 * upp : 0;  // hide labels that would be unreadable
    if (t.dataset.hide) fs = 0;
    if (t.dataset.kind === "poi" && fs) fs = 12 * upp;
    t.setAttribute("font-size", fs); t.setAttribute("stroke-width", fs * 0.18);
    if (t.dataset.top) t.setAttribute("y", +t.dataset.top + fs * 1.1);
    if (t.dataset.below) t.setAttribute("y", +t.dataset.below + 22 * upp);
    t.style.display = fs ? "" : "none";
  }
  for (const c of $("assetLayer").querySelectorAll("circle.poi")) c.setAttribute("r", 13 * upp);
  for (const t of $("labelLayer").querySelectorAll(".poi-glyph")) { t.setAttribute("font-size", 10 * upp); }
  for (const h of $("drawLayer").querySelectorAll(".handle")) h.setAttribute("r", 10 * upp);
}

function renderLegend() {
  const L = $("legend");
  if (S.mode === "status") {
    L.innerHTML = Object.entries(STATUS).map(([k, s]) => {
      const n = S.assets.filter(a => a.kind === "machine" && machineStatus(a.id) === k).length;
      return `<span class="item"><span class="sw" style="background:${s.hex}"></span>${s.icon} ${s.label} <b>${n}</b></span>`;
    }).join("");
  } else if (S.mode === "storage") {
    L.innerHTML = `<span class="item">Empty</span><span class="sw" style="width:140px;background:linear-gradient(90deg,rgb(174,205,255),rgb(22,70,180))"></span><span class="item">Full</span>
      <span class="item"><span class="sw" style="border:2px solid #dc3c3d"></span>90%+ full</span>`;
  } else {
    L.innerHTML = Object.entries(KIND_LABEL).map(([k, l]) => `<span class="item"><span class="sw" style="background:${KIND_TINT[k]}"></span>${l}</span>`).join("");
  }
}

// ------------------------------------------------------------------ map interaction (touch + mouse)
const pointers = new Map();
let gesture = null;
svg.addEventListener("pointerdown", ev => {
  svg.setPointerCapture(ev.pointerId);
  pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
  const handle = ev.target.classList?.contains("handle") ? ev.target : null;
  if (pointers.size === 1) gesture = { type: "tap", sx: ev.clientX, sy: ev.clientY, vb: { ...S.vb }, target: ev.target, handle };
  else if (pointers.size === 2) {
    const [a, b] = [...pointers.values()];
    gesture = { type: "pinch", d: Math.hypot(a.x - b.x, a.y - b.y), vb: { ...S.vb }, mid: toWorld((a.x + b.x) / 2, (a.y + b.y) / 2) };
  }
});
svg.addEventListener("pointermove", ev => {
  if (!pointers.has(ev.pointerId)) return;
  pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
  if (!gesture) return;
  const r = svg.getBoundingClientRect();
  if (gesture.type === "pinch" && pointers.size === 2) {
    const [a, b] = [...pointers.values()];
    const k = gesture.d / Math.max(Math.hypot(a.x - b.x, a.y - b.y), 1);
    const vb = gesture.vb, w = vb.w * k, h = vb.h * k, [mx, my] = gesture.mid;
    const sx = ((a.x + b.x) / 2 - r.left) / r.width, sy = ((a.y + b.y) / 2 - r.top) / r.height;
    setViewBox({ x: mx - sx * w, y: my - sy * h, w, h });
    return;
  }
  const dx = ev.clientX - gesture.sx, dy = ev.clientY - gesture.sy;
  if (gesture.type === "tap" && Math.hypot(dx, dy) > 8) gesture.type = gesture.handle ? "handle" : "pan";
  if (gesture.type === "pan") {
    const k = gesture.vb.w / r.width;
    setViewBox({ ...gesture.vb, x: gesture.vb.x - dx * k, y: gesture.vb.y - dy * k });
  } else if (gesture.type === "handle") {
    const i = +gesture.handle.dataset.i, pt = toWorld(ev.clientX, ev.clientY);
    S.editHandles.poly[i] = pt;
    gesture.handle.setAttribute("cx", pt[0]); gesture.handle.setAttribute("cy", pt[1]);
    $("drawLayer").querySelector(".draw-path").setAttribute("points", S.editHandles.poly.map(p => p.join(",")).join(" "));
  }
});
const endPointer = ev => {
  pointers.delete(ev.pointerId);
  if (gesture?.type === "tap" && pointers.size === 0) onTap(ev, gesture.target);
  if (pointers.size === 0) gesture = null;
};
svg.addEventListener("pointerup", endPointer);
svg.addEventListener("pointercancel", ev => { pointers.delete(ev.pointerId); gesture = null; });
svg.addEventListener("wheel", ev => { ev.preventDefault(); const [x, y] = toWorld(ev.clientX, ev.clientY); zoomAt(ev.deltaY > 0 ? 1.15 : 1 / 1.15, x, y); }, { passive: false });
$("zoomIn").onclick = () => zoomAt(1 / 1.4, S.vb.x + S.vb.w / 2, S.vb.y + S.vb.h / 2);
$("zoomOut").onclick = () => zoomAt(1.4, S.vb.x + S.vb.w / 2, S.vb.y + S.vb.h / 2);
$("zoomFit").onclick = fit;

function onTap(ev, target) {
  if (S.drawing) { addDrawPoint(toWorld(ev.clientX, ev.clientY)); return; }
  const id = target?.dataset?.id;
  select(id || null);
}

function select(id, { zoom = false } = {}) {
  S.selected = id;
  try { history.replaceState(null, "", id ? "#" + encodeURIComponent(id) : location.pathname + location.search); } catch (e) {}
  S.metric = null;
  S.editHandles = null;
  renderAssets();
  renderPanel();
  if (id && zoom) zoomTo(S.byId[id]);
}

// ------------------------------------------------------------------ side panel
const panel = $("panel");
function statusPill(st) { const s = STATUS[st]; return `<span class="pill" style="background:${s.hex};color:${st === "idle" ? "#111" : "#fff"}"><span class="ico">${s.icon}</span>${s.label}</span>`; }

async function renderPanel() {
  const keepScroll = panel.scrollTop;
  const a = S.byId[S.selected];
  if (!a) { renderOverview(); return; }
  if (a.kind === "machine") await renderMachine(a);
  else if (["storage", "dunnage", "resin"].includes(a.kind)) await renderStorageAsset(a);
  else renderPlace(a);
  if (S.role === "admin") appendEditSection(a);
  panel.scrollTop = keepScroll;
}

function renderOverview() {
  const machines = S.assets.filter(a => a.kind === "machine");
  const counts = {}; machines.forEach(m => { const s = machineStatus(m.id); counts[s] = (counts[s] || 0) + 1; });
  const downs = machines.filter(m => ["down", "maintenance"].includes(machineStatus(m.id)))
    .map(m => ({ m, since: S.live.status_since[m.id] })).sort((x, y) => (x.since || "").localeCompare(y.since || ""));
  const full = S.live.storage.filter(s => s.pct != null && s.pct >= 90);
  const concerns = (S.plan?.concerns || []).filter(c => c.level !== "info").slice(0, 6);
  panel.innerHTML = `
    <h1>Plant overview</h1><div class="sub">Click any machine, rack or area for details.</div>
    <section><div class="summary-counts">
      ${["running", "idle", "setup", "down", "maintenance", "offline"].map(k => `<div class="tile"><div class="k" style="color:${STATUS[k].hex}">${STATUS[k].icon} ${STATUS[k].label}</div><div class="v">${counts[k] || 0}</div></div>`).join("")}
    </div></section>
    <section><h4>Machines down or in maintenance</h4>
      ${downs.length ? `<ul class="list">${downs.map(({ m, since }) => `<li><button class="row" data-goto="${esc(m.id)}">
        <span><span style="color:${STATUS[machineStatus(m.id)].hex}">${STATUS[machineStatus(m.id)].icon}</span> <b>${esc(m.name)}</b><br><span class="muted">${esc(val(m.id, "down_reason") || "No reason entered")}</span></span>
        <span class="r">${since ? ago(since) : ""}</span></button></li>`).join("")}</ul>` : `<div class="muted">Nothing down right now.</div>`}
    </section>
    <section><h4>Storage 90% full or more</h4>
      ${full.length ? `<ul class="list">${full.map(s => `<li><button class="row" data-goto="${esc(s.id)}"><span>${esc(s.name)}</span><span class="r">${Math.round(s.pct)}%</span></button></li>`).join("")}</ul>` : `<div class="muted">No storage areas near capacity.</div>`}
    </section>
    <section><h4>Planning concerns</h4>
      ${concerns.length ? `<ul class="list">${concerns.map(c => `<li><span><span class="tag lvl-${c.level}">${c.code.replace("_", " ")}</span> ${esc(c.message)}</span></li>`).join("")}</ul>` : `<div class="muted">No open planning concerns.</div>`}
    </section>`;
  bindGoto(panel);
}

function bindGoto(root) {
  root.querySelectorAll("[data-goto]").forEach(b => b.onclick = () => { showView("map"); select(b.dataset.goto, { zoom: true }); });
}

function tile(k, v, d = "") { return `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div>${d ? `<div class="d">${d}</div>` : ""}</div>`; }

async function renderMachine(a) {
  const id = a.id, st = machineStatus(id);
  let det;
  try { det = await api(`/api/assets/${encodeURIComponent(id)}/detail?hours=${S.hours}`); } catch (e) { panel.innerHTML = `<h1>${esc(a.name)}</h1><p class="muted">${esc(e.message)}</p>`; return; }
  if (S.selected !== id) return;
  const L = det.latest, v = k => L[k]?.v;
  const part = det.part, since = S.live.status_since[id];
  const stdCycle = part?.cycle_time_s, cyc = v("cycle_time_s");
  const rem = v("job_qty_remaining");
  const cur = (det.queue || []).find(j => j.current);
  const b = det.breakdown;
  const metrics = await api(`/api/metrics?asset=${encodeURIComponent(id)}`).catch(() => []);
  if (!S.metric || !metrics.includes(S.metric)) S.metric = metrics.includes("cycle_time_s") ? "cycle_time_s" : metrics[0];

  panel.innerHTML = `
    <h1>${esc(a.name)}</h1><div class="sub">${esc(a.id)}${a.subtype ? " · " + esc(a.subtype) : ""}${a.props.tonnage ? " · " + esc(a.props.tonnage) + " t" : ""}</div>
    ${statusPill(st)} <span class="muted">${since ? "for " + ago(since) : ""}</span>
    ${st === "down" || st === "maintenance" ? `<div class="reason">${esc(v("down_reason") || "No reason entered")}</div>` : ""}
    ${st === "offline" ? `<div class="reason muted">No status received in the last ${STALE_S / 60} minutes. Check the bridge or the machine's connection.</div>` : ""}
    <section class="tiles">
      ${tile("Part running", esc(v("current_part") || "–"), part ? esc(part.description || "") : "")}
      ${tile("Resin loaded", esc(v("current_resin") || "–"), v("hopper_kg") != null ? fmt(v("hopper_kg")) + " kg in hopper" : "")}
      ${tile("Cycle time", cyc != null ? fmt(cyc, 1) + " s" : "–", stdCycle ? `standard ${fmt(stdCycle, 1)} s` + (cyc && cyc > stdCycle * 1.05 ? ` <span style="color:var(--warning)">(+${fmt((cyc / stdCycle - 1) * 100)}%)</span>` : "") : "")}
      ${tile("OEE", v("oee") != null ? fmt(v("oee"), 1) + "%" : "–")}
      ${tile("Good parts (shift)", fmt(v("good_parts")), v("scrap_parts") != null ? fmt(v("scrap_parts")) + " scrap" : "")}
      ${tile("Job remaining", rem != null ? fmt(rem) + " pcs" : "–", cur ? "done about " + new Date(cur.end).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "")}
    </section>
    <section>
      <h4>History</h4>
      <div class="chips" id="rangeChips">${[[8, "8 h"], [24, "24 h"], [168, "7 days"], [720, "30 days"], [2160, "90 days"]].map(([h, l]) => `<button class="chip ${S.hours === h ? "on" : ""}" data-h="${h}">${l}</button>`).join("")}</div>
      <div class="stackbar">${Object.entries(b.pct).filter(([, p]) => p > 0).map(([k, p]) => `<span title="${esc((STATUS[k] || STATUS.offline).label)} ${p}%" style="width:${p}%;background:${(STATUS[k] || STATUS.offline).hex}"></span>`).join("")}</div>
      <div class="muted small">${Object.entries(b.pct).filter(([, p]) => p > 0).map(([k, p]) => `${(STATUS[k] || { label: k }).label} ${p}%`).join(" · ") || "No status history in this range"}</div>
      <section class="tiles">
        ${tile("Availability", b.pct.running != null ? b.pct.running + "%" : "–", "time running")}
        ${tile("Downtime events", b.down_events)}
        ${tile("MTTR", b.mttr_min != null ? fmt(b.mttr_min, 1) + " min" : "–", "mean time to repair")}
        ${tile("MTBF", b.mtbf_h != null ? fmt(b.mtbf_h, 1) + " h" : "–", "running time between failures")}
      </section>
    </section>
    ${b.top_reasons.length ? `<section><h4>Top downtime reasons</h4><ul class="list">${b.top_reasons.map(r => `<li><span>${esc(r.reason)}</span><span class="r">${fmt(r.minutes)} min</span></li>`).join("")}</ul></section>` : ""}
    <section><h4>Trend</h4>
      ${metrics.length ? `<select class="metric" id="metricSel">${metrics.map(m => `<option value="${esc(m)}" ${m === S.metric ? "selected" : ""}>${esc((METRIC_LABEL[m] || [m])[0])}</option>`).join("")}</select><div id="trend"></div>` : `<div class="muted">No numeric data recorded yet.</div>`}
    </section>
    ${(det.queue || []).filter(j => !j.current).length ? `<section><h4>Planned next</h4><ul class="list">${det.queue.filter(j => !j.current).map(j => `<li><span><b>${esc(j.part)}</b> × ${fmt(j.qty)}${j.changeover_min ? ` <span class="muted">(+${fmt(j.changeover_min)} min changeover)</span>` : ""}</span><span class="r">${new Date(j.start).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}</span></li>`).join("")}</ul></section>` : ""}
    ${b.recent_downs.length ? `<section><h4>Recent stops</h4><ul class="list">${b.recent_downs.map(d => `<li><span>${new Date(d.start).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}<br><span class="muted">${esc(d.reason || "Unspecified")}</span></span><span class="r">${d.end ? fmt(d.minutes) + " min" : "ongoing"}</span></li>`).join("")}</ul></section>` : ""}
    <section><h4>Can run</h4><div class="muted">${det.can_run.length ? det.can_run.map(esc).join(", ") : "Not set in the parts master."}</div></section>
    ${a.props.notes ? `<section><h4>Notes</h4><div>${esc(a.props.notes)}</div></section>` : ""}`;

  panel.querySelectorAll("#rangeChips .chip").forEach(c => c.onclick = () => { S.hours = +c.dataset.h; renderPanel(); });
  const sel = $("metricSel");
  if (sel) { sel.onchange = () => { S.metric = sel.value; drawTrend(id); }; drawTrend(id); }
}

async function drawTrend(id) {
  const box = $("trend"); if (!box || !S.metric) return;
  const h = await api(`/api/history?asset=${encodeURIComponent(id)}&metric=${encodeURIComponent(S.metric)}&hours=${S.hours}`);
  if (S.selected !== id) return;
  Charts.lineChart(box, h.points, { unit: (METRIC_LABEL[S.metric] || [, ""])[1] });
}

async function renderStorageAsset(a) {
  const det = await api(`/api/assets/${encodeURIComponent(a.id)}/detail`);
  if (S.selected !== a.id) return;
  const s = S.live.storage.find(x => x.id === a.id) || {};
  const pct = s.pct;
  const isResin = a.kind === "resin";
  const barColor = pct >= 90 ? "var(--critical)" : pct >= 75 ? "var(--warning)" : "var(--accent)";
  panel.innerHTML = `
    <h1>${esc(a.name)}</h1><div class="sub">${esc(KIND_LABEL[a.kind])} · ${esc(a.id)}</div>
    <section class="tiles">
      ${tile(isResin ? "On hand" : "Stored", fmt(s.used) + " " + esc(s.unit || ""), "")}
      ${tile("Capacity", s.capacity ? fmt(s.capacity) + " " + esc(s.unit || "") : "Not set", "")}
    </section>
    ${pct != null ? `<section><h4>Fill level ${fmt(pct)}%</h4><div class="bar"><span style="width:${Math.min(pct, 100)}%;background:${barColor}"></span></div>
      <div class="muted small" style="margin-top:6px">${fmt(Math.max(s.capacity - s.used, 0))} ${esc(s.unit)} free</div></section>` : ""}
    <section><h4>${isResin ? "Resin grades here" : "Contents"}</h4>
      ${det.contents?.length ? `<table class="tbl"><tr><th>${isResin ? "Resin" : "Part"}</th><th class="num">${isResin ? "kg" : "Qty"}</th>${isResin ? "" : '<th class="num">Min</th>'}</tr>
        ${det.contents.map(c => isResin ? `<tr><td>${esc(c.resin)}</td><td class="num">${fmt(c.kg)}</td></tr>`
          : `<tr><td><b>${esc(c.part)}</b><br><span class="muted small">${esc(c.description || "")}</span></td><td class="num">${fmt(c.qty)}</td><td class="num">${c.min_stock ? fmt(c.min_stock) : "–"}</td></tr>`).join("")}</table>`
        : `<div class="muted">No inventory reported for this location.</div>`}
    </section>
    ${a.props.notes ? `<section><h4>Notes</h4><div>${esc(a.props.notes)}</div></section>` : ""}`;
}

function renderPlace(a) {
  panel.innerHTML = `<h1>${esc(a.name)}</h1><div class="sub">${esc(a.subtype || KIND_LABEL[a.kind])}</div>
    ${a.props.notes ? `<section><div style="font-size:1.1rem;line-height:1.5">${esc(a.props.notes)}</div></section>` : ""}
    ${a.props.contact ? `<section><h4>Contact</h4><div>${esc(a.props.contact)}</div></section>` : ""}`;
}

function appendEditSection(a) {
  const sec = document.createElement("section");
  sec.innerHTML = `<h4>Edit (admin)</h4><div class="actions" style="justify-content:flex-start">
    <button class="btn" id="eProps">Edit details</button><button class="btn" id="eShape">Edit outline</button>
    <button class="btn danger" id="eDel">Delete</button></div>`;
  panel.appendChild(sec);
  $("eProps").onclick = () => assetForm(a);
  $("eShape").onclick = () => { S.editHandles = { id: a.id, poly: a.polygon.map(p => [...p]) }; renderEditHandles(); showEditBar(true); };
  $("eDel").onclick = async () => {
    if (!confirm(`Delete ${a.name} from the map? This does not touch any plant system.`)) return;
    await api(`/api/assets/${encodeURIComponent(a.id)}`, { method: "DELETE" });
    S.selected = null; await loadAssets();
  };
}

// ------------------------------------------------------------------ edit mode: drawing and outline editing
function renderEditHandles() {
  const g = $("drawLayer"); g.innerHTML = "";
  const poly = S.drawing ? S.drawing.points : S.editHandles?.poly;
  if (!poly) return;
  svgEl(S.drawing?.type === "rect" && poly.length === 1 ? "polyline" : "polygon", { points: poly.map(p => p.join(",")).join(" "), class: "draw-path" }, g);
  poly.forEach((p, i) => { const h = svgEl("circle", { cx: p[0], cy: p[1], r: 6, class: "handle" }, g); h.dataset.i = i; });
  updateLabelSizes();
}
function showEditBar(editingShape) {
  $("finishDraw").hidden = !(S.drawing || editingShape);
  $("cancelDraw").hidden = !(S.drawing || editingShape);
  $("finishDraw").textContent = editingShape ? "Save outline" : "Finish shape";
}
function startDraw(type) {
  S.drawing = { type, points: [] }; S.editHandles = null;
  $("drawHint").textContent = type === "rect" ? "Click two opposite corners." : "Click each corner of the outline, then press Finish shape. Drag to move the map, scroll or pinch to zoom.";
  showEditBar(false); renderEditHandles();
}
function addDrawPoint(pt) {
  const d = S.drawing;
  if (d.type === "rect") {
    d.points.push(pt);
    if (d.points.length === 2) {
      const [[x0, y0], [x1, y1]] = d.points;
      d.points = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
      renderEditHandles(); finishDraw(); return;
    }
  } else d.points.push(pt);
  renderEditHandles();
}
async function finishDraw() {
  if (S.editHandles) {
    const a = S.byId[S.editHandles.id];
    await api(`/api/assets/${encodeURIComponent(a.id)}`, { method: "PUT", body: { ...a, polygon: S.editHandles.poly } });
    S.editHandles = null; showEditBar(false); await loadAssets(); toast("Outline saved"); return;
  }
  const pts = S.drawing.points;
  if (pts.length < 3 && !(pts.length === 1)) { toast("Need at least 3 corners (or 1 tap for a point of interest)"); return; }
  const poly = pts.map(p => p.map(v => Math.round(v * 100) / 100));
  cancelDraw();
  assetForm({ id: "", name: "", kind: poly.length === 1 ? "poi" : "machine", subtype: "", polygon: poly, props: {} }, true);
}
function cancelDraw() { S.drawing = null; S.editHandles = null; $("drawHint").textContent = ""; showEditBar(false); renderEditHandles(); }
$("drawPoly").onclick = () => startDraw("poly");
$("drawRect").onclick = () => startDraw("rect");
$("finishDraw").onclick = finishDraw;
$("cancelDraw").onclick = cancelDraw;

function modal(html) { $("modalCard").innerHTML = html; $("modal").hidden = false; }
function closeModal() { $("modal").hidden = true; }
$("modal").addEventListener("pointerdown", ev => { if (ev.target === $("modal")) closeModal(); });

function assetForm(a, isNew = false) {
  const p = a.props || {};
  modal(`<h3>${isNew ? "New map item" : "Edit " + esc(a.name)}</h3>
    <div class="form">
      <label>ID</label><input id="fId" value="${esc(a.id)}" ${isNew ? "" : "disabled"} placeholder="Must match the data feed, e.g. IMM-07">
      <label>Name</label><input id="fName" value="${esc(a.name)}" placeholder="Press 7 (450 t Engel)">
      <label>Short label</label><input id="fShort" value="${esc(p.short || "")}" placeholder="Shown on the map, e.g. 7">
      <label>Type</label><select id="fKind">${Object.entries(KIND_LABEL).map(([k, l]) => `<option value="${k}" ${a.kind === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <label>Subtype</label><input id="fSub" value="${esc(a.subtype || "")}" placeholder="IMM, robot, rack, silo, gaylord, restroom, exit...">
      <label>Capacity</label><input id="fCap" type="number" min="0" value="${esc(p.capacity ?? "")}" placeholder="Storage: parts, containers or kg">
      <label>Capacity unit</label><input id="fUnit" value="${esc(p.unit || "")}" placeholder="parts, containers, kg">
      <label>Tonnage</label><input id="fTon" type="number" min="0" value="${esc(p.tonnage ?? "")}">
      <label>Changeover (min)</label><input id="fCo" type="number" min="0" value="${esc(p.changeover_min ?? "")}" placeholder="Default from settings">
      <label>Efficiency (0-1)</label><input id="fEff" type="number" min="0" max="1" step="0.01" value="${esc(p.efficiency ?? "")}" placeholder="Default 0.85">
      <label>Notes</label><textarea id="fNotes">${esc(p.notes || "")}</textarea>
    </div>
    <div class="actions"><button class="btn" id="fCancel">Cancel</button><button class="btn primary" id="fSave">Save</button></div>`);
  $("fCancel").onclick = closeModal;
  $("fSave").onclick = async () => {
    const id = $("fId").value.trim();
    if (!id || !$("fName").value.trim()) { toast("ID and name are required"); return; }
    if (isNew && S.byId[id]) { toast("That ID already exists"); return; }
    const num = x => x.value === "" ? undefined : +x.value;
    const props = { ...p, short: $("fShort").value.trim() || undefined, capacity: num($("fCap")), unit: $("fUnit").value.trim() || undefined,
      tonnage: num($("fTon")), changeover_min: num($("fCo")), efficiency: num($("fEff")), notes: $("fNotes").value.trim() || undefined };
    Object.keys(props).forEach(k => props[k] === undefined && delete props[k]);
    try {
      await api(`/api/assets/${encodeURIComponent(id)}`, { method: "PUT", body: { name: $("fName").value.trim(), kind: $("fKind").value, subtype: $("fSub").value.trim() || null, polygon: a.polygon, props } });
      closeModal(); await loadAssets(); select(id);
    } catch (e) { toast(e.message); }
  };
}

$("planFile").onchange = async ev => {
  const f = ev.target.files[0]; if (!f) return;
  if (S.assets.length && !confirm("Replace the floor plan? Existing outlines keep their coordinates, so the new plan must use the same drawing origin and units.")) { ev.target.value = ""; return; }
  const form = new FormData(); form.append("file", f);
  toast(`Uploading ${f.name} (${(f.size / 1e6).toFixed(1)} MB). Large CAD files can take a minute to convert...`, 60000);
  try {
    const r = await api("/api/layout/upload", { method: "POST", form });
    toast("Floor plan loaded"); await loadLayout(); fit();
    if (r.layers?.length > 1) layersDialog();
  } catch (e) { toast("Upload failed: " + e.message, 6000); }
  ev.target.value = "";
};
$("layersBtn").onclick = layersDialog;
async function layersDialog() {
  const r = await api("/api/layout/layers");
  if (!r.layers.length) { toast("Layers are only available for DXF uploads"); return; }
  const hidden = new Set(r.hidden);
  modal(`<h3>CAD layers</h3><p class="muted">Untick layers you do not need on screen (dimensions, text, hatching, furniture). Fewer layers draw faster.</p>
    <div class="layer-list">${r.layers.map(l => `<label><input type="checkbox" value="${esc(l.name)}" ${hidden.has(l.name) ? "" : "checked"}> ${esc(l.name)} <span class="muted small">(${l.entities})</span></label>`).join("")}</div>
    <div class="actions"><button class="btn" id="lCancel">Cancel</button><button class="btn primary" id="lApply">Apply</button></div>`);
  $("lCancel").onclick = closeModal;
  $("lApply").onclick = async () => {
    const hide = [...$("modalCard").querySelectorAll("input[type=checkbox]")].filter(c => !c.checked).map(c => c.value);
    toast("Re-rendering plan...", 60000);
    await api("/api/layout/layers", { method: "POST", body: { hidden_layers: hide } });
    closeModal(); await loadLayout(); toast("Plan updated");
  };
}

// ------------------------------------------------------------------ sign in
$("lockBtn").onclick = () => {
  if (S.role !== "viewer") { S.role = "viewer"; S.pin = null; try { sessionStorage.clear(); } catch (e) {} applyRole(); return; }
  let pin = "";
  modal(`<h3>Sign in</h3><p class="muted">Admin PIN: edit map and settings. Planner PIN: deliveries and parts.</p>
    <div class="pin-dots" id="pinDots"></div>
    <div class="pinpad">${[1, 2, 3, 4, 5, 6, 7, 8, 9, "C", 0, "OK"].map(k => `<button data-k="${k}">${k}</button>`).join("")}</div>`);
  $("modalCard").querySelectorAll(".pinpad button").forEach(b => b.onclick = async () => {
    const k = b.dataset.k;
    if (k === "C") pin = "";
    else if (k === "OK") {
      try { const r = await api("/api/auth", { method: "POST", body: { pin } }); S.pin = pin; S.role = r.role;
        try { sessionStorage.setItem("plantmap.pin", pin); sessionStorage.setItem("plantmap.role", r.role); } catch (e) {}
        closeModal(); applyRole(); toast(`Signed in as ${r.role}`);
      } catch (e) { pin = ""; toast("Wrong PIN"); }
    } else pin += k;
    $("pinDots").textContent = "•".repeat(pin.length);
  });
};
function applyRole() {
  $("lockBtn").textContent = S.role === "viewer" ? "Sign in" : `${S.role[0].toUpperCase() + S.role.slice(1)} · Sign out`;
  $("lockBtn").classList.toggle("signed-in", S.role !== "viewer");
  $("editTools").hidden = S.role !== "admin";
  if (S.role !== "admin") cancelDraw();
  renderPanel(); renderPlanning();
}

// ------------------------------------------------------------------ search / wayfinding
$("search").addEventListener("input", () => {
  const q = $("search").value.trim().toLowerCase(), box = $("searchResults");
  if (!q) { box.hidden = true; return; }
  const hits = S.assets.filter(a => [a.id, a.name, a.subtype, a.props.notes, a.props.short].some(x => x && String(x).toLowerCase().includes(q))).slice(0, 12);
  const partHits = (S.parts || []).filter(p => p.id.toLowerCase().includes(q) || (p.description || "").toLowerCase().includes(q)).slice(0, 5);
  box.innerHTML = hits.map(a => `<button data-id="${esc(a.id)}"><span>${esc(a.name)}</span><span class="muted">${esc(a.subtype || KIND_LABEL[a.kind])}</span></button>`).join("") +
    partHits.map(p => `<button data-part="${esc(p.id)}"><span>Part ${esc(p.id)}</span><span class="muted">where is it stored / running?</span></button>`).join("") ||
    `<div class="muted" style="padding:12px">Nothing found</div>`;
  box.hidden = false;
  box.querySelectorAll("button[data-id]").forEach(b => b.onclick = () => { box.hidden = true; $("search").value = ""; showView("map"); select(b.dataset.id, { zoom: true }); flash(b.dataset.id); });
  box.querySelectorAll("button[data-part]").forEach(b => b.onclick = () => { box.hidden = true; $("search").value = ""; findPart(b.dataset.part); });
});
document.addEventListener("pointerdown", ev => { if (!ev.target.closest(".search-wrap")) $("searchResults").hidden = true; });
function flash(id) { const n = $("assetLayer").querySelector(`[data-id="${CSS.escape(id)}"]`); if (n) { n.classList.remove("flash"); void n.getBBox(); n.classList.add("flash"); } }
async function findPart(part) {
  const inv = await api("/api/inventory");
  const locs = inv.parts.filter(r => r.part === part);
  const running = S.assets.filter(a => a.kind === "machine" && val(a.id, "current_part") === part);
  modal(`<h3>Part ${esc(part)}</h3>
    <h4 class="muted">Running on</h4>${running.length ? running.map(a => `<button class="btn" data-goto="${esc(a.id)}">${esc(a.name)}</button> `).join("") : '<div class="muted">Not running right now.</div>'}
    <h4 class="muted" style="margin-top:16px">Stored at</h4>${locs.length ? `<table class="tbl">${locs.map(l => `<tr><td><button class="btn" data-goto="${esc(l.location)}">${esc(S.byId[l.location]?.name || l.location)}</button></td><td class="num">${fmt(l.qty)}</td></tr>`).join("")}</table>` : '<div class="muted">None in stock.</div>'}
    <div class="actions"><button class="btn" onclick="document.getElementById('modal').hidden=true">Close</button></div>`);
  $("modalCard").querySelectorAll("[data-goto]").forEach(b => b.onclick = () => { closeModal(); showView("map"); select(b.dataset.goto, { zoom: true }); flash(b.dataset.goto); });
}

// ------------------------------------------------------------------ views
function showView(v) {
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.view === v));
  document.querySelectorAll(".view").forEach(s => s.classList.toggle("active", s.id === "view-" + v));
  if (v === "map" && !S.vb) fit();
  if (v === "storage") renderStoragePage();
  if (v === "planning") refreshPlan();
}
document.querySelectorAll(".tab").forEach(t => t.onclick = () => showView(t.dataset.view));
$("mapMode").querySelectorAll("button").forEach(b => b.onclick = () => {
  S.mode = b.dataset.mode; $("mapMode").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
  renderAssets(); renderLegend();
});

async function renderStoragePage() {
  const inv = await api("/api/inventory");
  const card = s => {
    const c = s.pct >= 90 ? "var(--critical)" : s.pct >= 75 ? "var(--warning)" : "var(--accent)";
    return `<div class="card" data-goto="${esc(s.id)}"><div class="t"><span>${esc(s.name)}</span><span class="muted small">${esc(KIND_LABEL[s.kind])}</span></div>
      <div class="n">${fmt(s.used)} <small>/ ${s.capacity ? fmt(s.capacity) : "?"} ${esc(s.unit)}</small></div>
      ${s.pct != null ? `<div class="bar"><span style="width:${Math.min(s.pct, 100)}%;background:${c}"></span></div><div class="muted small" style="margin-top:6px">${fmt(s.pct)}% full</div>` : '<div class="muted small">Set a capacity on the map to see fill level</div>'}</div>`;
  };
  $("storageCards").innerHTML = S.live.storage.filter(s => s.kind !== "resin").map(card).join("") || '<div class="muted">No storage areas drawn yet.</div>';
  $("resinCards").innerHTML = S.live.storage.filter(s => s.kind === "resin").map(card).join("") || '<div class="muted">No resin storage drawn yet.</div>';
  const presses = S.assets.filter(a => a.kind === "machine").sort((x, y) => x.name.localeCompare(y.name, undefined, { numeric: true }));
  $("loadedResin").innerHTML = `<tr><th>Machine</th><th>Resin loaded</th><th class="num">Hopper kg</th><th>Part</th></tr>` +
    presses.map(a => `<tr><td>${esc(a.name)}</td><td>${esc(val(a.id, "current_resin") || "–")}</td><td class="num">${fmt(val(a.id, "hopper_kg"))}</td><td>${esc(val(a.id, "current_part") || "–")}</td></tr>`).join("");
  const byGrade = {}; inv.resin.forEach(r => byGrade[r.resin] = (byGrade[r.resin] || 0) + r.kg);
  const need = Object.fromEntries((S.plan?.resin_demand || []).map(d => [d.resin, d.need_kg]));
  const inUse = {}; presses.forEach(a => { const r = val(a.id, "current_resin"); if (r) inUse[r] = (inUse[r] || 0) + 1; });
  const grades = [...new Set([...Object.keys(byGrade), ...Object.keys(need)])].sort();
  $("resinByGrade").innerHTML = `<tr><th>Resin</th><th class="num">On hand kg</th><th class="num">Needed for planned work kg</th><th class="num">Presses running it</th><th>Status</th></tr>` +
    grades.map(g => { const short = (need[g] || 0) > (byGrade[g] || 0);
      return `<tr><td>${esc(g)}</td><td class="num">${fmt(byGrade[g])}</td><td class="num">${fmt(need[g])}</td><td class="num">${inUse[g] || 0}</td><td>${short ? '<span class="tag lvl-serious">⚠ Short</span>' : '<span class="tag lvl-ok">✓ OK</span>'}</td></tr>`; }).join("");
  const totals = {}; inv.parts.forEach(r => { totals[r.part] = totals[r.part] || { qty: 0, min: r.min_stock, desc: r.description, locs: [] }; totals[r.part].qty += r.qty; totals[r.part].locs.push(r.location); });
  (S.parts || []).forEach(p => { if (!totals[p.id]) totals[p.id] = { qty: 0, min: p.min_stock, desc: p.description, locs: [] }; });
  $("partsOnHand").innerHTML = `<tr><th>Part</th><th>Description</th><th class="num">On hand</th><th class="num">Minimum</th><th>Where</th><th>Status</th></tr>` +
    Object.entries(totals).sort().map(([p, t]) => { const low = t.min && t.qty < t.min;
      return `<tr><td><b>${esc(p)}</b></td><td>${esc(t.desc || "")}</td><td class="num">${fmt(t.qty)}</td><td class="num">${t.min ? fmt(t.min) : "–"}</td>
        <td>${t.locs.map(l => esc(S.byId[l]?.name || l)).join(", ")}</td><td>${low ? '<span class="tag lvl-warning">▼ Low</span>' : '<span class="tag lvl-ok">✓ OK</span>'}</td></tr>`; }).join("");
  bindGoto($("view-storage"));
}

// ------------------------------------------------------------------ planning
async function refreshPlan() {
  try {
    [S.plan, S.orders, S.parts] = await Promise.all([api("/api/plan"), api("/api/orders"), api("/api/parts")]);
  } catch (e) { return; }
  renderPlanning();
}
function renderPlanning() {
  if (!S.plan) return;
  const canPlan = S.role === "admin" || S.role === "planner";
  $("planGenerated").textContent = "Checked " + new Date(S.plan.generated).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const icon = { critical: "✖", serious: "⚠", warning: "⚠", info: "ℹ" };
  const row = c => `<div class="concern"><span class="tag lvl-${c.level}">${icon[c.level]} ${esc(c.code.replace(/_/g, " "))}</span><span>${esc(c.message)}</span></div>`;
  const main = S.plan.concerns.filter(c => c.level !== "info"), notes = S.plan.concerns.filter(c => c.level === "info");
  $("concerns").innerHTML = (main.length ? main.map(row).join("") : '<div class="concern"><span class="tag lvl-ok">\u2713 OK</span><span>All deliveries can be met with the current plan.</span></div>') +
    (notes.length ? `<details class="notes" ${S.notesOpen ? "open" : ""}><summary>${notes.length} planning note${notes.length > 1 ? "s" : ""} (resin changes, stock after deliveries)</summary>${notes.map(row).join("")}</details>` : "");
  const det = $("concerns").querySelector("details"); if (det) det.ontoggle = () => S.notesOpen = det.open;

  $("ofPart").innerHTML = S.parts.map(p => `<option value="${esc(p.id)}">${esc(p.id)}${p.description ? " · " + esc(p.description) : ""}</option>`).join("");
  $("orderForm").querySelectorAll("input,select,button").forEach(x => x.disabled = !canPlan);
  $("ofHint").hidden = canPlan;

  const res = Object.fromEntries(S.plan.orders.map(o => [o.id, o]));
  const stateTag = s => ({ ok: '<span class="tag lvl-ok">✓ On track</span>', at_risk: '<span class="tag lvl-warning">⚠ At risk</span>', late: '<span class="tag lvl-critical">✖ Late</span>',
    no_machine: '<span class="tag lvl-critical">✖ No machine</span>', unknown_part: '<span class="tag lvl-critical">✖ Unknown part</span>' }[s] || s);
  $("ordersTbl").innerHTML = `<tr><th>Due</th><th>Part</th><th class="num">Qty</th><th>Customer</th><th class="num">From stock</th><th class="num">To make</th><th>Machine</th><th>Projected finish</th><th class="num">Slack h</th><th>Status</th><th></th></tr>` +
    S.orders.map(o => { const r = res[o.id] || {};
      return `<tr><td>${esc(o.due)}</td><td><b>${esc(o.part)}</b></td><td class="num">${fmt(o.qty)}</td><td>${esc(o.customer || "")}</td><td class="num">${fmt(r.from_stock)}</td><td class="num">${fmt(r.to_make)}</td>
      <td>${esc(S.byId[r.machine]?.name || r.machine || "–")}</td><td>${r.finish ? new Date(r.finish).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "–"}</td>
      <td class="num">${fmt(r.slack_h, 1)}</td><td>${stateTag(r.state)}</td><td>${canPlan ? `<button class="btn" data-del="${o.id}">Remove</button>` : ""}</td></tr>`; }).join("");
  $("ordersTbl").querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { if (!confirm("Remove this delivery?")) return; await api(`/api/orders/${b.dataset.del}`, { method: "DELETE" }); refreshPlan(); });

  renderGantt(res);

  $("partsTbl").innerHTML = `<tr><th>Part</th><th>Description</th><th>Resin</th><th class="num">Weight g</th><th class="num">Cavities</th><th class="num">Cycle s</th><th class="num">Min stock</th><th>Machines</th><th></th></tr>` +
    S.parts.map(p => `<tr><td><b>${esc(p.id)}</b></td><td>${esc(p.description || "")}</td><td>${esc(p.resin || "")}</td><td class="num">${fmt(p.part_weight_g, 1)}</td><td class="num">${p.cavities}</td>
      <td class="num">${fmt(p.cycle_time_s, 1)}</td><td class="num">${fmt(p.min_stock)}</td><td>${p.machines.map(m => esc(S.byId[m]?.props.short || m)).join(", ")}</td>
      <td>${canPlan ? `<button class="btn" data-part="${esc(p.id)}">Edit</button>` : ""}</td></tr>`).join("");
  $("partsTbl").querySelectorAll("[data-part]").forEach(b => b.onclick = () => partForm(S.parts.find(p => p.id === b.dataset.part)));
  $("addPart").hidden = !canPlan;
}
function renderGantt(res) {
  const jobs = S.plan.jobs, box = $("gantt");
  const machines = S.assets.filter(a => a.kind === "machine").sort((x, y) => x.name.localeCompare(y.name, undefined, { numeric: true }));
  if (!machines.length) { box.innerHTML = '<div class="muted">No machines on the map yet.</div>'; return; }
  const t0 = Date.now();
  const ends = jobs.map(j => new Date(j.end).getTime()).concat(S.plan.orders.map(o => new Date(o.due).getTime()));
  const t1 = Math.max(t0 + 2 * 864e5, Math.min(Math.max(...ends, t0) + 6 * 36e5, t0 + 30 * 864e5));
  const X = t => ((Math.min(Math.max(t, t0), t1) - t0) / (t1 - t0)) * 100;
  const days = []; const d = new Date(t0); d.setHours(0, 0, 0, 0);
  for (let t = d.getTime() + 864e5; t < t1; t += 864e5) days.push(t);
  const step = Math.ceil(days.length / 14);
  box.innerHTML = `<div class="axis">${days.filter((_, i) => i % step === 0).map(t => `<span style="left:${X(t)}%">${new Date(t).toLocaleDateString([], { weekday: "short", day: "numeric" })}</span>`).join("")}</div>` +
    machines.map(m => `<div class="row"><div>${esc(m.name)}</div><div class="lane">
      ${jobs.filter(j => j.machine === m.id).map(j => { const s = new Date(j.start).getTime(), e = new Date(j.end).getTime(), co = j.changeover_min * 6e4;
        const st = j.order ? res[j.order]?.state : "";
        return (co ? `<div class="co" style="left:${X(s)}%;width:${Math.max(X(s + co) - X(s), .3)}%" title="Changeover ${j.changeover_min} min"></div>` : "") +
          `<div class="job ${j.current ? "current" : ""} ${st}" style="left:${X(s + co)}%;width:${Math.max(X(e) - X(s + co), .4)}%" title="${esc(j.part)} x ${fmt(j.qty)}${j.order ? " for order #" + j.order : " (current job)"}\n${new Date(s).toLocaleString()} to ${new Date(e).toLocaleString()}">${esc(j.part)}</div>`; }).join("")}
      ${S.plan.orders.filter(o => o.machine === m.id).map(o => `<div class="duemark" style="left:${X(new Date(o.due).getTime())}%" title="Order #${o.id} due"></div>`).join("")}
    </div></div>`).join("") +
    `<div class="muted small" style="margin-top:8px">Grey = current job, hatched = changeover, red line = delivery deadline. Click a bar for details.</div>`;
  box.querySelectorAll("[title]").forEach(n => n.onclick = () => toast(n.title.replace("\n", " · "), 5000));
}
$("orderForm").onsubmit = async ev => {
  ev.preventDefault();
  try {
    await api("/api/orders", { method: "POST", body: { part: $("ofPart").value, qty: +$("ofQty").value, due: $("ofDue").value, customer: $("ofCustomer").value || null } });
    $("ofQty").value = ""; $("ofCustomer").value = ""; await refreshPlan(); toast("Delivery added and plan re-checked");
  } catch (e) { toast(e.message); }
};
$("addPart").onclick = () => partForm(null);
function partForm(p) {
  const isNew = !p; p = p || { id: "", machines: [], cavities: 1, cycle_time_s: 30, part_weight_g: 0, min_stock: 0 };
  const machines = S.assets.filter(a => a.kind === "machine");
  modal(`<h3>${isNew ? "New part" : "Part " + esc(p.id)}</h3><div class="form">
    <label>Part number</label><input id="pId" value="${esc(p.id)}" ${isNew ? "" : "disabled"}>
    <label>Description</label><input id="pDesc" value="${esc(p.description || "")}">
    <label>Resin</label><input id="pResin" value="${esc(p.resin || "")}" placeholder="Must match resin names in the feed">
    <label>Part weight g</label><input id="pW" type="number" step="0.1" min="0" value="${esc(p.part_weight_g)}">
    <label>Cavities</label><input id="pCav" type="number" min="1" value="${esc(p.cavities)}">
    <label>Cycle time s</label><input id="pCyc" type="number" step="0.1" min="0.1" value="${esc(p.cycle_time_s)}">
    <label>Mold</label><input id="pMold" value="${esc(p.mold || "")}">
    <label>Minimum stock</label><input id="pMin" type="number" min="0" value="${esc(p.min_stock)}">
    <label>Can run on</label><div class="layer-list" style="max-height:220px">${machines.map(m => `<label><input type="checkbox" value="${esc(m.id)}" ${p.machines.includes(m.id) ? "checked" : ""}> ${esc(m.name)}</label>`).join("")}</div>
    </div><div class="actions">${isNew ? "" : '<button class="btn danger" id="pDel">Delete</button>'}<button class="btn" id="pCancel">Cancel</button><button class="btn primary" id="pSave">Save</button></div>`);
  $("pCancel").onclick = closeModal;
  if (!isNew) $("pDel").onclick = async () => { if (!confirm("Delete part " + p.id + "?")) return; await api(`/api/parts/${encodeURIComponent(p.id)}`, { method: "DELETE" }); closeModal(); refreshPlan(); };
  $("pSave").onclick = async () => {
    const id = $("pId").value.trim(); if (!id) { toast("Part number required"); return; }
    try {
      await api(`/api/parts/${encodeURIComponent(id)}`, { method: "PUT", body: { description: $("pDesc").value || null, resin: $("pResin").value || null,
        part_weight_g: +$("pW").value || 0, cavities: +$("pCav").value || 1, cycle_time_s: +$("pCyc").value || 30, mold: $("pMold").value || null,
        min_stock: +$("pMin").value || 0, machines: [...$("modalCard").querySelectorAll(".layer-list input:checked")].map(c => c.value) } });
      closeModal(); refreshPlan();
    } catch (e) { toast(e.message); }
  };
}

// ------------------------------------------------------------------ data loading
async function loadLayout() { S.layout = await api("/api/layout"); renderBackground(); }
async function loadAssets() {
  S.assets = await api("/api/assets"); S.byId = Object.fromEntries(S.assets.map(a => [a.id, a]));
  renderBackground(); renderAssets(); renderLegend(); renderPanel();
}
async function refreshLive() {
  try {
    S.live = await api("/api/live");
    const last = S.live.last_ingest?.ts, age = last ? (Date.now() - new Date(last).getTime()) / 1000 : Infinity;
    $("feed").className = "feed " + (age < 60 ? "ok" : "stale");
    $("feedText").textContent = age === Infinity ? "No live data yet" : age < 60 ? "Live" : `Feed stale (${ago(last)})`;
  } catch (e) { $("feed").className = "feed stale"; $("feedText").textContent = "Server unreachable"; return; }
  renderAssets(); renderLegend();
  if (!S.selected || S.byId[S.selected]?.kind !== "machine" || (Date.now() - (refreshLive.lastPanel || 0)) > 15000) {
    refreshLive.lastPanel = Date.now(); renderPanel();
  }
  if ($("view-storage").classList.contains("active")) renderStoragePage();
}
function tickClock() { $("clock").textContent = new Date().toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }); }

// Optional wall-display mode (open the page with ?kiosk): return to the overview after a few idle minutes.
const KIOSK = new URLSearchParams(location.search).has("kiosk");
["pointerdown", "keydown", "wheel"].forEach(e => document.addEventListener(e, () => S.lastTouch = Date.now(), { passive: true }));
setInterval(() => {
  if (KIOSK && Date.now() - S.lastTouch > IDLE_RESET_MS && (S.selected || !$("view-map").classList.contains("active")) && !S.drawing && $("modal").hidden) {
    showView("map"); select(null); fit();
  }
}, 15000);
window.addEventListener("resize", () => { if (S.vb) fit(); });

(async function init() {
  applyRole();
  tickClock(); setInterval(tickClock, 15000);
  await loadLayout();
  await refreshLive();
  await loadAssets();
  fit();
  await refreshPlan();
  const linked = decodeURIComponent(location.hash.slice(1));   // shareable links, e.g. /#IMM-07
  if (linked && S.byId[linked]) select(linked, { zoom: true }); else renderPanel();
  setInterval(refreshLive, LIVE_MS);
  setInterval(refreshPlan, PLAN_MS);
})();
})();
