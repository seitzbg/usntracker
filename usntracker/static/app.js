"use strict";

const SVG = "http://www.w3.org/2000/svg";
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const num = new Intl.NumberFormat("en-US");
const $ = (id) => document.getElementById(id);

let data = null;
let pollTimer = null;
let cooldownUntil = 0;

const monthLong = (m) => MONTHS[+m.slice(5, 7) - 1] + " " + m.slice(0, 4);
const monthShort = (m) => MONTHS[+m.slice(5, 7) - 1].slice(0, 3) + " " + m.slice(0, 4);
const monthTick = (m) => MONTHS[+m.slice(5, 7) - 1].slice(0, 3) + " ’" + m.slice(2, 4);
const dayShort = (d) => MONTHS[+d.slice(5, 7) - 1].slice(0, 3) + " " + +d.slice(8, 10);

function svg(name, attrs, text) {
  const el = document.createElementNS(SVG, name);
  for (const key in attrs) el.setAttribute(key, attrs[key]);
  if (text != null) el.textContent = text;
  return el;
}

function niceScale(max) {
  if (max <= 0) return { top: 5, step: 1 };
  const raw = max / 5;
  const pow = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * pow).find((s) => s >= raw);
  return { top: Math.ceil(max / step) * step, step: Math.max(1, step) };
}

function ago(isoTime, now) {
  const mins = Math.max(0, Math.round((now - new Date(isoTime)) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return mins + (mins === 1 ? " minute ago" : " minutes ago");
  const hours = Math.round(mins / 60);
  if (hours < 48) return hours + (hours === 1 ? " hour ago" : " hours ago");
  return Math.round(hours / 24) + " days ago";
}

function renderText() {
  const s = data.summary;
  const range = monthShort(s.first_month) + " \u2013 " + monthShort(s.last_month);
  const pending = data.status.initial_sync_pending;
  const dash = "\u2014";
  const current = $("current");

  if (pending) {
    // Totals over a half-loaded window would mislead, so hold them back.
    $("lede").textContent = "Loading two years of notices for the first time. This takes a few minutes.";
    current.hidden = true;
    for (const id of ["t-total", "t-avg", "t-change", "t-peak"]) $(id).textContent = dash;
    for (const id of ["t-change-sub", "t-peak-month"]) $(id).textContent = "";
    $("t-range").textContent = range;
  } else {
    let lede = "Canonical published " + num.format(s.total) + " security notices in the " + s.full_months +
      " full months from " + range + ", about " + num.format(s.avg_per_month) + " a month.";
    if (s.change_pct != null) {
      lede += " The latest 12 months had " + Math.abs(s.change_pct) + "% " + (s.change_pct >= 0 ? "more" : "fewer") +
        " notices than the 12 before, and " + monthLong(s.peak_month) + " was the busiest full month with " +
        num.format(s.peak_total) + ".";
    }
    $("lede").textContent = lede;

    current.hidden = false;
    current.textContent = monthLong(s.current_month) + " is not over yet and has " + num.format(s.current_total) +
      " notices through " + dayShort(s.through) +
      (s.current_total > s.peak_total ? ", already more than any full month in the period." : ".");

    $("t-total").textContent = num.format(s.total);
    $("t-range").textContent = range;
    $("t-avg").textContent = num.format(s.avg_per_month);
    $("t-change").textContent = s.change_pct == null ? dash :
      (s.change_pct > 0 ? "+" : s.change_pct < 0 ? "\u2212" : "") + Math.abs(s.change_pct) + "%";
    $("t-change-sub").textContent = num.format(s.last12) + " vs " + num.format(s.prior12) + " notices";
    $("t-peak").textContent = num.format(s.peak_total);
    $("t-peak-month").textContent = monthLong(s.peak_month);
  }

  const body = $("rows");
  body.replaceChildren(...data.months.map((r) => {
    const tr = document.createElement("tr");
    const label = monthShort(r.month) + (r.partial ? " (through " + dayShort(s.through) + ")" : "");
    for (const text of [label, num.format(r.usn), num.format(r.lsn), num.format(r.total)]) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    }
    return tr;
  }));
}

function renderChart() {
  const el = $("chart");
  const rows = data.months;
  const s = data.summary;
  const W = Math.max(280, el.clientWidth || 640);
  const H = 320;
  const m = { t: 26, r: 10, b: 28, l: 44 };
  const step = (W - m.l - m.r) / rows.length;
  const gap = Math.max(2, Math.min(8, step * 0.22));
  const bw = Math.max(1, step - gap);
  const scale = niceScale(Math.max(...rows.map((r) => r.total)));
  const x = (i) => m.l + i * step;
  const y = (v) => H - m.b - (v / scale.top) * (H - m.t - m.b);

  const root = svg("svg", {
    viewBox: "0 0 " + W + " " + H,
    role: "img",
    "aria-label": "Bar chart of Ubuntu security notices published per month, " +
      monthShort(rows[0].month) + " to " + monthShort(rows[rows.length - 1].month),
  });

  for (let v = 0; v <= scale.top + 1e-9; v += scale.step) {
    if (v > 0) root.appendChild(svg("line", { class: "grid", x1: m.l, x2: W - m.r, y1: y(v) + 0.5, y2: y(v) + 0.5 }));
    root.appendChild(svg("text", { class: "tick", x: m.l - 6, y: y(v), dy: "0.32em", "text-anchor": "end" }, num.format(v)));
  }

  const every = [1, 2, 3, 6, 12].find((k) => k * step >= 58) || 12;
  rows.forEach((r, i) => {
    if ((+r.month.slice(5, 7) - 1) % every === 0) {
      root.appendChild(svg("text", { class: "tick", x: x(i) + step / 2, y: H - m.b + 17, "text-anchor": "middle" }, monthTick(r.month)));
    }
  });

  const bars = rows.map((r, i) => {
    const x0 = x(i) + gap / 2, y0 = y(r.total), h = y(0) - y0, rr = Math.min(4, bw / 2, h);
    const d = "M" + x0 + "," + (y0 + h) + "V" + (y0 + rr) + "Q" + x0 + "," + y0 + " " + (x0 + rr) + "," + y0 +
      "H" + (x0 + bw - rr) + "Q" + (x0 + bw) + "," + y0 + " " + (x0 + bw) + "," + (y0 + rr) + "V" + (y0 + h) + "Z";
    const bar = svg("path", { class: r.partial ? "bar partial" : "bar", d: d });
    root.appendChild(bar);
    return bar;
  });

  root.appendChild(svg("line", { class: "axis", x1: m.l, x2: W - m.r, y1: y(0) + 0.5, y2: y(0) + 0.5 }));

  if (s.total > 0 && !data.status.initial_sync_pending) {
    const ya = y(s.avg_per_month);
    root.appendChild(svg("line", { class: "ref", x1: m.l, x2: W - m.r, y1: ya, y2: ya }));
    root.appendChild(svg("text", { class: "tick", x: m.l + 4, y: ya - 5 }, "avg " + num.format(s.avg_per_month)));
  }

  rows.forEach((r, i) => {
    if (!(r.partial || r.month === s.peak_month) || r.total === 0) return;
    const nearEdge = x(i) + step / 2 > W - m.r - 44;
    root.appendChild(svg("text", {
      class: "value",
      x: nearEdge ? x(i) + gap / 2 + bw : x(i) + step / 2,
      y: y(r.total) - 6,
      "text-anchor": nearEdge ? "end" : "middle",
    }, num.format(r.total) + (r.partial ? " (to " + dayShort(s.through) + ")" : "")));
  });

  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  const tipTitle = document.createElement("span"), tipValue = document.createElement("b"), tipSplit = document.createElement("span");
  tip.append(tipTitle, tipValue, tipSplit);

  const show = (r, i) => {
    bars.forEach((bar, j) => bar.classList.toggle("dim", j !== i));
    tipTitle.textContent = monthLong(r.month) + (r.partial ? ", through " + dayShort(s.through) : "");
    tipValue.textContent = num.format(r.total) + " notices";
    tipSplit.textContent = num.format(r.usn) + " USN · " + num.format(r.lsn) + " LSN";
    tip.hidden = false;
    const k = (el.clientWidth || W) / W;
    const left = Math.max(0, Math.min((el.clientWidth || W) - tip.offsetWidth, (x(i) + step / 2) * k - tip.offsetWidth / 2));
    tip.style.left = left + "px";
    tip.style.top = Math.max(0, y(r.total) - tip.offsetHeight - 10) + "px";
  };
  const hide = () => {
    tip.hidden = true;
    bars.forEach((bar) => bar.classList.remove("dim"));
  };

  rows.forEach((r, i) => {
    const hit = svg("rect", { class: "hit", x: x(i), y: m.t, width: step, height: H - m.t - m.b });
    for (const type of ["pointerenter", "pointermove", "pointerdown"]) hit.addEventListener(type, () => show(r, i));
    hit.addEventListener("pointerleave", hide);
    root.appendChild(hit);
  });

  el.replaceChildren(root, tip);
}

function renderStatus(status) {
  const now = new Date(status.now);
  const running = status.running;
  $("daily-at").textContent = status.daily_at_utc;

  const warning = $("warning");
  if (status.initial_sync_pending) {
    warning.hidden = false;
    warning.textContent = "The first full load is still running, so these counts are incomplete. " +
      num.format(status.notices_stored) + " notices loaded so far.";
  } else if (status.last_error) {
    warning.hidden = false;
    warning.textContent = "The last update failed, so the counts may be out of date.";
  } else {
    warning.hidden = true;
  }

  $("updated").textContent = status.last_sync_at
    ? "Updated " + ago(status.last_sync_at, now) + " · " + status.last_sync_at.replace("T", " ").replace(":00Z", "Z").replace("Z", " UTC")
    : "Not updated yet";

  cooldownUntil = Date.now() + status.refresh_available_in * 1000;
  const button = $("refresh");
  const note = $("refresh-note");
  if (running) {
    button.disabled = true;
    note.textContent = "Updating… " + running.pages + " pages read, " + running.added + " new";
  } else if (status.refresh_available_in > 0) {
    button.disabled = true;
    note.textContent = "Refresh available in " + Math.ceil(status.refresh_available_in / 60) + " min";
  } else {
    button.disabled = false;
    if (note.textContent.startsWith("Updating") || note.textContent.startsWith("Refresh available")) note.textContent = "";
  }
  return Boolean(running);
}

async function load() {
  const response = await fetch("/api/data", { cache: "no-store" });
  if (!response.ok) throw new Error("HTTP " + response.status);
  data = await response.json();
  renderText();
  renderChart();
  return renderStatus(data.status);
}

function poll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    try {
      const response = await fetch("/api/status", { cache: "no-store" });
      const status = await response.json();
      const wasPending = data && data.status.initial_sync_pending;
      if (renderStatus(status)) {
        if (wasPending) await load();
        poll();
      } else {
        await load();
        schedule();
      }
    } catch (err) {
      poll();
    }
  }, 3000);
}

// Re-check on a slow timer so an open tab picks up the daily update, and so the
// button re-enables when the cooldown ends.
function schedule() {
  clearTimeout(pollTimer);
  const untilCooldown = cooldownUntil - Date.now();
  const wait = untilCooldown > 0 ? Math.min(untilCooldown + 500, 300000) : 300000;
  pollTimer = setTimeout(() => start(), wait);
}

async function start() {
  try {
    if (await load()) poll(); else schedule();
  } catch (err) {
    $("lede").textContent = "The counts could not be loaded. Try again shortly.";
    schedule();
  }
}

$("refresh").addEventListener("click", async () => {
  const button = $("refresh");
  button.disabled = true;
  $("refresh-note").textContent = "Starting…";
  try {
    const response = await fetch("/api/refresh", { method: "POST", headers: { "X-Requested-With": "usntracker" } });
    const body = await response.json();
    if (body.status && renderStatus(body.status)) poll(); else schedule();
  } catch (err) {
    $("refresh-note").textContent = "Refresh failed. Try again shortly.";
    button.disabled = false;
  }
});

let resizeTimer = null;
new ResizeObserver(() => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (data) renderChart(); }, 100);
}).observe($("chart"));

start();
