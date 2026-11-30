/* Minimal dependency-free SVG line chart with min/max band and a touch/hover crosshair.
   Kept local (no CDN) so the TV works on an isolated plant network. */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs = {}, parent) => {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  };

  function niceTicks(min, max, count) {
    if (min === max) { min -= 1; max += 1; }
    const span = max - min;
    const step0 = Math.pow(10, Math.floor(Math.log10(span / count)));
    const err = (count * step0) / span;
    const step = step0 * (err <= 0.15 ? 10 : err <= 0.35 ? 5 : err <= 0.75 ? 2 : 1);
    const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
    const out = [];
    for (let v = lo; v <= hi + step / 2; v += step) out.push(+v.toFixed(10));
    return out;
  }

  function fmtNum(v) {
    if (v == null || isNaN(v)) return "";
    const a = Math.abs(v);
    if (a >= 1e6) return (v / 1e6).toFixed(1) + "M";
    if (a >= 1e4) return (v / 1e3).toFixed(0) + "k";
    if (a >= 100) return v.toFixed(0);
    if (a >= 10) return v.toFixed(1);
    return v.toFixed(2);
  }

  function fmtTime(d, spanH) {
    if (spanH <= 36) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  }

  function lineChart(container, points, { unit = "", height = 200 } = {}) {
    container.innerHTML = "";
    container.classList.add("chart");
    if (!points.length) {
      container.innerHTML = '<div class="muted" style="padding:24px 0">No history recorded for this range yet.</div>';
      return;
    }
    const W = container.clientWidth || 400, H = height;
    const m = { l: 44, r: 10, t: 10, b: 24 };
    const xs = points.map(p => new Date(p.t).getTime());
    const lo = Math.min(...points.map(p => p.min ?? p.avg)), hi = Math.max(...points.map(p => p.max ?? p.avg));
    const ticks = niceTicks(lo, hi, 4);
    const y0 = ticks[0], y1 = ticks[ticks.length - 1];
    const x0 = xs[0], x1 = xs[xs.length - 1] === x0 ? x0 + 1 : xs[xs.length - 1];
    const X = t => m.l + ((t - x0) / (x1 - x0)) * (W - m.l - m.r);
    const Y = v => m.t + (1 - (v - y0) / (y1 - y0 || 1)) * (H - m.t - m.b);
    const spanH = (x1 - x0) / 36e5;

    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, height: H }, container);
    const grid = el("g", { class: "grid" }, svg);
    const axis = el("g", { class: "axis" }, svg);
    ticks.forEach(v => {
      el("line", { x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }, grid);
      el("text", { x: m.l - 6, y: Y(v) + 4, "text-anchor": "end" }, axis).textContent = fmtNum(v);
    });
    const nX = Math.max(2, Math.floor((W - m.l) / 90));
    for (let i = 0; i <= nX; i++) {
      const t = x0 + ((x1 - x0) * i) / nX;
      el("text", { x: X(t), y: H - 6, "text-anchor": i === 0 ? "start" : i === nX ? "end" : "middle" }, axis).textContent = fmtTime(new Date(t), spanH);
    }
    if (points.some(p => p.min != null && p.max != null && p.min !== p.max)) {
      const top = points.map((p, i) => `${X(xs[i])},${Y(p.max)}`);
      const bot = points.map((p, i) => `${X(xs[i])},${Y(p.min)}`).reverse();
      el("polygon", { class: "band", points: top.concat(bot).join(" ") }, svg);
    }
    el("path", { class: "series", d: points.map((p, i) => `${i ? "L" : "M"}${X(xs[i])},${Y(p.avg)}`).join("") }, svg);

    const xh = el("line", { class: "xhair", y1: m.t, y2: H - m.b, visibility: "hidden" }, svg);
    const dot = el("circle", { class: "dotm", r: 5, visibility: "hidden" }, svg);
    const hit = el("rect", { x: m.l, y: 0, width: W - m.l - m.r, height: H, fill: "transparent" }, svg);
    const tip = document.getElementById("tooltip");
    const show = ev => {
      const r = svg.getBoundingClientRect();
      const px = ((ev.clientX - r.left) / r.width) * W;
      let best = 0, bd = Infinity;
      xs.forEach((t, i) => { const d = Math.abs(X(t) - px); if (d < bd) { bd = d; best = i; } });
      const p = points[best];
      xh.setAttribute("x1", X(xs[best])); xh.setAttribute("x2", X(xs[best])); xh.setAttribute("visibility", "visible");
      dot.setAttribute("cx", X(xs[best])); dot.setAttribute("cy", Y(p.avg)); dot.setAttribute("visibility", "visible");
      tip.hidden = false;
      tip.innerHTML = `<b>${fmtNum(p.avg)} ${unit}</b><br><span style="color:#aaa">${new Date(p.t).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}` +
        (p.min !== p.max ? `<br>range ${fmtNum(p.min)} to ${fmtNum(p.max)}` : "") + "</span>";
      tip.style.left = Math.min(ev.clientX + 14, window.innerWidth - 200) + "px";
      tip.style.top = ev.clientY - 50 + "px";
    };
    const hide = () => { tip.hidden = true; xh.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); };
    hit.addEventListener("pointermove", show);
    hit.addEventListener("pointerdown", show);
    hit.addEventListener("pointerleave", hide);
    hit.addEventListener("pointerup", ev => { if (ev.pointerType !== "mouse") setTimeout(hide, 1500); });
  }

  window.Charts = { lineChart, fmtNum };
})();
