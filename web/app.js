// ---- configurable variables --------------------------------------------
const DATA_URL = "data/status.json";
const REFRESH_INTERVAL_MS = 15000;
const UPS_OK_STATES = ["Utility"];
const UPS_WARN_STATES = ["On Smart Boost", "On Smart Trim", "Timed Sleeping"];

// Subway-map station layout. x/y are in the SVG's viewBox.
// "from" is the parent station/node this one draws a line back to.
// "color" is the line/station color. "labelPos" controls where the text
// sits relative to the dot: "above", "below", or "right" (default).
const INTERNET = { x: 60, y: 150 };
const STATIONS = [
  { id: "arris",       label: "Cable Modem",         x: 170, y: 150, from: "internet", color: "#f2994a", labelPos: "above" },
  { id: "router",      label: "Router",              x: 350, y: 150, from: "arris",    color: "#f2994a", labelPos: "above" },
  { id: "ups",         label: "APC UPS",             x: 620, y: 30,  from: "router",   color: "#c34fd6", labelPos: "below" },
  { id: "wlc",         label: "WLC / APs",           x: 620, y: 150, from: "router",   color: "#3fb950", labelPos: "below" },
  { id: "proxmox",     label: "Proxmox Host",        x: 620, y: 270, from: "router",   color: "#4f8fd6", labelPos: "below",
    extraDeviceIds: ["proxmox_vms"] },
  { id: "homeassistant", label: "Home Assistant",    x: 620, y: 390, from: "router",   color: "#2dd4bf", labelPos: "below" },
  // Own station for the Cloudflare Tunnel, sitting between Internet and
  // the Beacon WLC -- the tunnel is what actually carries that connection.
  { id: "cloudflare_tunnel", label: "Cloudflare Tunnel", x: 200, y: 220, from: "internet", color: "#eab308", labelPos: "below", labelOffsetX: -28 },
  // Horizontally centered under the router hub, level with Proxmox.
  // Fed from the Cloudflare Tunnel station now, not directly from
  // Internet -- reflects that the tunnel is the actual link.
  { id: "beacon_wlc",  label: "Beacon WLC",          x: 350, y: 270, from: "cloudflare_tunnel", color: "#8b949e", external: true, labelPos: "below" },
];
const STATION_RADIUS = 7;
const HIT_RADIUS = 16;
const INTERNET_DOWN_COLOR = "#f85149";
const CLOUD_NORMAL_COLOR = "#565f70";
// --------------------------------------------------------------------------

let latestDevices = {};

function fmtLabel(key) {
  return key.replace(/_/g, " ");
}

// Python's %z gives "-0400" (no colon); Date() parses that inconsistently
// across browsers, so normalize to "-04:00" before parsing.
function parseGeneratedAt(str) {
  if (!str) return null;
  const fixed = str.replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
  const d = new Date(fixed);
  return isNaN(d.getTime()) ? null : d;
}

function relativeTime(date) {
  if (!date) return "unknown";
  const diffMin = Math.round((Date.now() - date.getTime()) / 60000);
  if (diffMin < 1) return "just now";
  if (diffMin === 1) return "1 minute ago";
  if (diffMin < 60) return `${diffMin} minutes ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr === 1) return "1 hour ago";
  if (diffHr < 24) return `${diffHr} hours ago`;
  const diffDay = Math.round(diffHr / 24);
  return `${diffDay} day${diffDay === 1 ? "" : "s"} ago`;
}

function estTimestamp(date) {
  if (!date) return "unknown";
  return date.toLocaleString("en-US", {
    timeZone: "America/New_York", month: "short", day: "numeric",
    hour: "numeric", minute: "2-digit", timeZoneName: "short",
  });
}

function statusClassFor(deviceId, metrics) {
  const hasNull = Object.values(metrics || {}).some((v) => v === null || v === undefined);
  if (deviceId === "ups" && metrics && metrics.status) {
    if (UPS_OK_STATES.includes(metrics.status)) return "ok";
    if (UPS_WARN_STATES.includes(metrics.status)) return "warn";
    return "bad";
  }
  if (deviceId === "cloudflare_tunnel" && metrics && metrics.tunnel_status) {
    if (metrics.tunnel_status === "healthy") return "ok";
    if (metrics.tunnel_status === "degraded" || metrics.tunnel_status === "inactive") return "warn";
    return "bad"; // "down" or anything unexpected
  }
  if (!metrics || Object.keys(metrics).length === 0) return "bad";
  return hasNull ? "bad" : "ok";
}

// Combines status across a station's own device plus any extraDeviceIds,
// taking the worst of the group. Most stations only have one device id.
const STATUS_RANK = { ok: 0, warn: 1, bad: 2 };
function combinedStatus(deviceIds) {
  let worst = "ok";
  for (const id of deviceIds) {
    const cls = statusClassFor(id, latestDevices[id]);
    if (STATUS_RANK[cls] > STATUS_RANK[worst]) worst = cls;
  }
  return worst;
}

function bezierPath(x1, y1, x2, y2) {
  const midX = (x1 + x2) / 2;
  return `M ${x1},${y1} C ${midX},${y1} ${midX},${y2} ${x2},${y2}`;
}

function svgEl(tag, attrs) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

// Simple "circles + ellipse" cloud icon -- no external icon library needed.
function buildCloud(cx, cy) {
  const g = svgEl("g", { class: "cloud", id: "internet-cloud" });
  const fill = "#565f70";
  g.appendChild(svgEl("ellipse", { class: "cloud-shape", cx, cy: cy + 8, rx: 34, ry: 13, fill }));
  g.appendChild(svgEl("circle", { class: "cloud-shape", cx: cx - 16, cy: cy - 2, r: 15, fill }));
  g.appendChild(svgEl("circle", { class: "cloud-shape", cx: cx + 4, cy: cy - 11, r: 19, fill }));
  g.appendChild(svgEl("circle", { class: "cloud-shape", cx: cx + 23, cy: cy, r: 13, fill }));
  const label = svgEl("text", {
    class: "station-label", x: cx, y: cy + 4, fill: "#0d1117",
    "text-anchor": "middle", "font-size": "11", "font-weight": "600",
  });
  label.textContent = "Internet";
  g.appendChild(label);
  return g;
}

function buildMap() {
  const svg = document.getElementById("topology");
  svg.innerHTML = "";
  const byId = Object.fromEntries(STATIONS.map((s) => [s.id, s]));

  // All station lines, same solid subway-map style.
  for (const s of STATIONS) {
    const parent = s.from === "internet" ? INTERNET : byId[s.from];
    if (!parent) continue;
    const path = bezierPath(parent.x, parent.y, s.x, s.y);
    svg.appendChild(svgEl("path", {
      d: path, fill: "none", stroke: s.color, "stroke-width": 3, "stroke-linecap": "round",
    }));
  }

  svg.appendChild(buildCloud(INTERNET.x, INTERNET.y));

  // Updated-time text lives in the map's own empty upper-left corner
  // instead of a separate header block above it.
  const updatedText = svgEl("text", {
    id: "updated-text", x: 12, y: 22, fill: "#8b949e", "font-size": "12",
  });
  updatedText.textContent = "";
  svg.appendChild(updatedText);

  for (const s of STATIONS) {
    const group = svgEl("g", { class: "station-group", "data-id": s.id });

    const label = svgEl("text", {
      class: "station-label",
      x: s.x + (s.labelOffsetX || 0),
      y: s.labelPos === "above" ? s.y - 16 : s.y + 24,
      fill: s.external ? "#8b949e" : "#e6e6e6",
      "text-anchor": "middle",
    });
    label.textContent = s.label;
    group.appendChild(label);

    const circle = svgEl("circle", {
      class: "station-circle", cx: s.x, cy: s.y, r: STATION_RADIUS,
      fill: s.color, stroke: "#131417", "stroke-width": 3,
      id: `circle-${s.id}`,
    });
    group.appendChild(circle);

    const hit = svgEl("circle", {
      class: "station-hit", cx: s.x, cy: s.y, r: HIT_RADIUS, fill: "transparent",
    });
    group.appendChild(hit);

    group.addEventListener("mousemove", (e) => showTooltip(e, [s.id, ...(s.extraDeviceIds || [])], s.label));
    group.addEventListener("mouseleave", hideTooltip);

    svg.appendChild(group);
  }

  // Internet cloud gets hover too -- shows ping reachability/latency.
  const cloud = svg.querySelector("#internet-cloud");
  if (cloud) {
    cloud.addEventListener("mousemove", (e) => showTooltip(e, ["internet"], "Internet"));
    cloud.addEventListener("mouseleave", hideTooltip);
  }
}

function formatDuration(date) {
  if (!date) return "unknown";
  const diffMs = Date.now() - date.getTime();
  const diffDays = Math.floor(diffMs / 86400000);
  if (diffDays >= 1) return `${diffDays}d`;
  const diffHours = Math.floor(diffMs / 3600000);
  if (diffHours >= 1) return `${diffHours}h`;
  const diffMinutes = Math.floor(diffMs / 60000);
  return `${diffMinutes}m`;
}

function renderMetricRow(key, value) {
  // Home Assistant reports a boot timestamp, not a duration -- show it as
  // human-readable uptime instead of a raw ISO string, and drop it under
  // the "uptime" label rather than "last boot".
  if (key === "last_boot") {
    const bootDate = parseGeneratedAt(value);
    return `<div class="metric-row"><span>uptime</span><span class="v">${formatDuration(bootDate)}</span></div>`;
  }
  // All other *_uptime_days-style metrics: truncate to whole days, no
  // decimals, everywhere they appear.
  if (/uptime_days$/i.test(key) && typeof value === "number") {
    return `<div class="metric-row"><span>${fmtLabel(key)}</span><span class="v">${Math.trunc(value)}d</span></div>`;
  }
  if (value === null || value === undefined) {
    return `<div class="metric-row"><span>${fmtLabel(key)}</span><span class="v">—</span></div>`;
  }
  // Multi-line values (e.g. a list of AP names, one per line) get their
  // own stacked block instead of being crammed into a single flex row.
  if (typeof value === "string" && value.includes("\n")) {
    const items = value
      .split("\n")
      .map((line) => `<div class="metric-list-item">${line}</div>`)
      .join("");
    return `<div class="metric-block"><div class="metric-label">${fmtLabel(key)}</div>${items}</div>`;
  }
  return `<div class="metric-row"><span>${fmtLabel(key)}</span><span class="v">${value}</span></div>`;
}

function showTooltip(evt, deviceIds, label) {
  const tooltip = document.getElementById("tooltip");
  const merged = {};
  for (const id of deviceIds) Object.assign(merged, latestDevices[id] || {});
  const cls = combinedStatus(deviceIds);

  const rows = Object.entries(merged)
    .map(([k, v]) => renderMetricRow(k, v))
    .join("");

  tooltip.innerHTML = `
    <div class="tooltip-title"><span class="status-dot ${cls}"></span>${label}</div>
    ${rows || '<div class="metric-row"><span>no data</span></div>'}
  `;
  tooltip.style.display = "block";

  // Clamp to viewport so a tall tooltip (e.g. Home Assistant's ~11 rows)
  // never gets cut off or pushed outside the iframe -- flips to the other
  // side of the cursor if it would overflow right/bottom.
  const rect = tooltip.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  let left = evt.clientX + 16;
  let top = evt.clientY + 16;
  if (left + rect.width > vw) left = evt.clientX - rect.width - 16;
  if (top + rect.height > vh) top = evt.clientY - rect.height - 16;
  tooltip.style.left = `${Math.max(4, left)}px`;
  tooltip.style.top = `${Math.max(4, top)}px`;
}

function hideTooltip() {
  document.getElementById("tooltip").style.display = "none";
}

async function refresh() {
  let data;
  try {
    const resp = await fetch(`${DATA_URL}?_=${Date.now()}`, { cache: "no-store" });
    data = await resp.json();
  } catch (err) {
    const el = document.getElementById("updated-text");
    if (el) el.textContent = "Failed to load status.json";
    return;
  }
  latestDevices = data.devices || {};

  const generatedAt = parseGeneratedAt(data.generated_at);
  const updatedText = document.getElementById("updated-text");
  if (updatedText) {
    updatedText.textContent = generatedAt
      ? `Updated: ${relativeTime(generatedAt)}`
      : `Updated: ${data.generated_at || "unknown"}`;
    // Native SVG tooltip on hover -- exact EST time without adding clutter.
    let title = updatedText.querySelector("title");
    if (!title) {
      title = svgEl("title", {});
      updatedText.appendChild(title);
    }
    title.textContent = generatedAt ? estTimestamp(generatedAt) : "";
  }

  // Recolor each station's ring to reflect live status without redrawing
  // the whole map (avoids flicker / losing hover state on refresh).
  for (const s of STATIONS) {
    const circle = document.getElementById(`circle-${s.id}`);
    if (!circle) continue;
    const cls = combinedStatus([s.id, ...(s.extraDeviceIds || [])]);
    circle.setAttribute("stroke", cls === "bad" ? "#f85149" : "#131417");
  }

  // Internet cloud turns red when the ping check to the configured host is down.
  const internetMetrics = latestDevices.internet;
  const internetDown = internetMetrics && internetMetrics.reachable === false;
  document.querySelectorAll(".cloud-shape").forEach((el) => {
    el.setAttribute("fill", internetDown ? INTERNET_DOWN_COLOR : CLOUD_NORMAL_COLOR);
  });
}

// iOS Safari (and touch browsers generally) simulate mousemove/mouseenter
// on tap to trigger hover-based UI, but there's no touch equivalent of
// mouseleave when you tap empty space -- so a tapped-open tooltip never
// closes on its own. This dismisses it on any tap/click that lands
// outside a station or the Internet cloud, which is the standard fix for
// "hover" UIs on touch devices.
document.addEventListener("click", (e) => {
  if (!e.target.closest(".station-group") && !e.target.closest("#internet-cloud")) {
    hideTooltip();
  }
});
document.addEventListener("touchstart", (e) => {
  if (!e.target.closest(".station-group") && !e.target.closest("#internet-cloud")) {
    hideTooltip();
  }
});

buildMap();
refresh();
setInterval(refresh, REFRESH_INTERVAL_MS);
