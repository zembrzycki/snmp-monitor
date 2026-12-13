/**
 * netinfo-topology-card
 * ----------------------
 * Native Home Assistant Lovelace custom card. Ports the netinfo-monitor
 * subway-map visualization to run as a real <ha-card> element instead of
 * an iframed webpage -- so it inherits theme styling (background,
 * border-radius, box-shadow, text colors) automatically, the same way
 * every other card on the dashboard does, with no cross-origin/iframe
 * transparency fighting.
 *
 * Data source: reads directly from the sensor.network_* entities that
 * netinfo-monitor's collector already pushes to Home Assistant -- no
 * new backend work, this is a pure frontend rewrite. Updates reactively
 * via the hass object HA's frontend already pushes to every card, no
 * polling needed.
 *
 * Install: copy this file to /config/www/netinfo-topology-card.js, add
 * it as a dashboard resource (Settings -> Dashboards -> Resources ->
 * Add Resource -> /local/netinfo-topology-card.js -> JavaScript Module),
 * then add a card with `type: custom:netinfo-topology-card`.
 */

// ---- station layout (same coordinates/colors as the web version) ------
const INTERNET = { x: 60, y: 150 };
const STATIONS = [
  { id: "arris",       entity: "sensor.network_arris",       label: "Cable Modem",  x: 170, y: 150, from: "internet", color: "#f2994a", labelPos: "above" },
  { id: "router",      entity: "sensor.network_router",      label: "Router",       x: 350, y: 150, from: "arris",    color: "#f2994a", labelPos: "above" },
  { id: "ups",         entity: "sensor.network_ups",         label: "APC UPS",      x: 620, y: 30,  from: "router",   color: "#c34fd6", labelPos: "below" },
  { id: "wlc",         entity: "sensor.network_wlc",         label: "WLC / APs",    x: 620, y: 150, from: "router",   color: "#3fb950", labelPos: "below" },
  { id: "proxmox",     entity: "sensor.network_proxmox",     label: "Proxmox Host", x: 620, y: 270, from: "router",   color: "#4f8fd6", labelPos: "below",
    extraEntities: ["sensor.network_proxmox_vms"] },
  { id: "homeassistant", entity: "sensor.network_homeassistant", label: "Home Assistant", x: 620, y: 390, from: "router", color: "#2dd4bf", labelPos: "below" },
  { id: "cloudflare_tunnel", entity: "sensor.network_cloudflare_tunnel", label: "Cloudflare Tunnel", x: 200, y: 220, from: "internet", color: "#eab308", labelPos: "below", labelOffsetX: -28 },
  { id: "beacon_wlc",  entity: "sensor.network_beacon_wlc",  label: "Beacon WLC",   x: 350, y: 270, from: "cloudflare_tunnel", color: "#8b949e", external: true, labelPos: "below" },
];
const STATION_RADIUS = 7;
const HIT_RADIUS = 16;
const INTERNET_DOWN_COLOR = "#f85149";
const CLOUD_NORMAL_COLOR = "#565f70";
const UPS_OK_STATES = ["Utility"];
const UPS_WARN_STATES = ["On Smart Boost", "On Smart Trim", "Timed Sleeping"];
// Anything the router's isp_active reports that ISN'T one of these means
// primary WAN is down and we're running on backup -- the router itself
// stays fully reachable/pollable during this, which would otherwise hide
// an active outage on the map.
const ROUTER_PRIMARY_ISP = ["Spectrum"];
const REFRESH_TIMER_MS = 30000; // relative "Updated: X ago" text ticks even with no new data
// --------------------------------------------------------------------------

function fmtLabel(key) {
  return key.replace(/_/g, " ");
}

function formatDuration(fromDate) {
  if (!fromDate || isNaN(fromDate.getTime())) return "—";
  const days = Math.floor((Date.now() - fromDate.getTime()) / 86400000);
  return `${days}d`;
}

function relativeTime(date) {
  if (!date || isNaN(date.getTime())) return "unknown";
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

function bezierPath(x1, y1, x2, y2) {
  const midX = (x1 + x2) / 2;
  return `M ${x1},${y1} C ${midX},${y1} ${midX},${y2} ${x2},${y2}`;
}

const SVG_NS = "http://www.w3.org/2000/svg";
function svgEl(doc, tag, attrs) {
  const el = doc.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  return el;
}

function buildCloud(doc, cx, cy) {
  const g = svgEl(doc, "g", { class: "cloud", id: "internet-cloud" });
  const fill = "#565f70";
  g.appendChild(svgEl(doc, "ellipse", { class: "cloud-shape", cx, cy: cy + 8, rx: 34, ry: 13, fill }));
  g.appendChild(svgEl(doc, "circle", { class: "cloud-shape", cx: cx - 16, cy: cy - 2, r: 15, fill }));
  g.appendChild(svgEl(doc, "circle", { class: "cloud-shape", cx: cx + 4, cy: cy - 11, r: 19, fill }));
  g.appendChild(svgEl(doc, "circle", { class: "cloud-shape", cx: cx + 23, cy: cy, r: 13, fill }));
  const label = svgEl(doc, "text", {
    class: "station-label", x: cx, y: cy + 4, fill: "#0d1117",
    "text-anchor": "middle", "font-size": "11", "font-weight": "600",
  });
  label.textContent = "Internet";
  g.appendChild(label);
  return g;
}

class NetinfoTopologyCard extends HTMLElement {
  setConfig(config) {
    this._config = config || {};
    if (!this._built) {
      this._build();
      this._built = true;
    }
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  getCardSize() {
    return 6;
  }

  // ---- one-time DOM construction -----------------------------------
  _build() {
    const shadow = this.attachShadow({ mode: "open" });
    shadow.innerHTML = `
      <style>
        ha-card {
          padding: 16px;
          position: relative;
          overflow: visible;
        }
        #topology {
          width: 100%;
          height: auto;
          display: block;
        }
        .station-label {
          font-size: 15px;
          font-family: var(--paper-font-body1_-_font-family, sans-serif);
        }
        .station-circle { cursor: pointer; }
        .station-hit { fill: transparent; cursor: pointer; }
        #updated-text { font-size: 12px; }
        #tooltip {
          position: fixed;
          display: none;
          background: var(--card-background-color, #1c1f26);
          border: 1px solid var(--divider-color, #333844);
          border-radius: 8px;
          padding: 10px 14px;
          font-size: 12px;
          line-height: 1.6;
          color: var(--primary-text-color, #e6e6e6);
          pointer-events: none;
          z-index: 1000;
          min-width: 160px;
          box-shadow: 0 6px 20px rgba(0, 0, 0, 0.5);
          max-height: 320px;
          overflow: hidden;
        }
        .metric-row { display: flex; justify-content: space-between; gap: 16px; color: var(--secondary-text-color, #8b949e); }
        .metric-row .v { color: var(--primary-text-color, #e6e6e6); white-space: pre-line; text-align: right; }
        .metric-block { margin-top: 4px; }
        .metric-label { color: var(--secondary-text-color, #8b949e); margin-bottom: 2px; }
        .metric-list-item { color: var(--primary-text-color, #e6e6e6); }
        .tooltip-title { font-weight: 600; font-size: 13px; margin-bottom: 6px; display: flex; align-items: center; gap: 6px; }
        .status-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; }
        .status-dot.ok { background: #3fb950; }
        .status-dot.warn { background: #d29922; }
        .status-dot.bad { background: #f85149; }
      </style>
      <ha-card>
        <svg id="topology" viewBox="0 0 780 440" xmlns="${SVG_NS}"></svg>
      </ha-card>
      <div id="tooltip"></div>
    `;
    this._svg = shadow.getElementById("topology");
    this._tooltip = shadow.getElementById("tooltip");
    this._buildMap();

    shadow.addEventListener("click", (e) => {
      if (!e.composedPath().some((el) => el.classList && (el.classList.contains("station-group") || el.id === "internet-cloud"))) {
        this._hideTooltip();
      }
    });
    shadow.addEventListener("touchstart", (e) => {
      if (!e.composedPath().some((el) => el.classList && (el.classList.contains("station-group") || el.id === "internet-cloud"))) {
        this._hideTooltip();
      }
    });

    // Keeps "Updated: X ago" ticking even between hass updates
    this._tickTimer = setInterval(() => this._updateTimestampText(), REFRESH_TIMER_MS);
  }

  disconnectedCallback() {
    if (this._tickTimer) clearInterval(this._tickTimer);
  }

  _buildMap() {
    const doc = this.shadowRoot.ownerDocument;
    const svg = this._svg;
    svg.innerHTML = "";
    const byId = Object.fromEntries(STATIONS.map((s) => [s.id, s]));

    for (const s of STATIONS) {
      const parent = s.from === "internet" ? INTERNET : byId[s.from];
      if (!parent) continue;
      svg.appendChild(svgEl(doc, "path", {
        d: bezierPath(parent.x, parent.y, s.x, s.y),
        fill: "none", stroke: s.color, "stroke-width": 3, "stroke-linecap": "round",
      }));
    }

    svg.appendChild(buildCloud(doc, INTERNET.x, INTERNET.y));

    const updatedText = svgEl(doc, "text", {
      id: "updated-text", x: 12, y: 22, fill: "#8b949e",
    });
    updatedText.textContent = "";
    svg.appendChild(updatedText);
    this._updatedTextEl = updatedText;

    for (const s of STATIONS) {
      const group = svgEl(doc, "g", { class: "station-group", "data-id": s.id });

      const label = svgEl(doc, "text", {
        class: "station-label",
        x: s.x + (s.labelOffsetX || 0),
        y: s.labelPos === "above" ? s.y - 16 : s.y + 24,
        fill: s.external ? "#8b949e" : "var(--primary-text-color, #e6e6e6)",
        "text-anchor": "middle",
      });
      label.textContent = s.label;
      group.appendChild(label);

      const circle = svgEl(doc, "circle", {
        class: "station-circle", cx: s.x, cy: s.y, r: STATION_RADIUS,
        fill: s.color, stroke: "var(--card-background-color, #131417)", "stroke-width": 3,
        id: `circle-${s.id}`,
      });
      group.appendChild(circle);

      const hit = svgEl(doc, "circle", {
        class: "station-hit", cx: s.x, cy: s.y, r: HIT_RADIUS, fill: "transparent",
      });
      group.appendChild(hit);

      group.addEventListener("mousemove", (e) => this._showTooltip(e, s));
      group.addEventListener("mouseleave", () => this._hideTooltip());
      group.addEventListener("click", (e) => e.stopPropagation());

      svg.appendChild(group);
    }

    const cloud = svg.querySelector("#internet-cloud");
    if (cloud) {
      cloud.addEventListener("mousemove", (e) => this._showTooltip(e, { id: "internet", entity: "sensor.network_internet", label: "Internet" }));
      cloud.addEventListener("mouseleave", () => this._hideTooltip());
      cloud.addEventListener("click", (e) => e.stopPropagation());
    }
  }

  // ---- data access ----------------------------------------------------
  _entityAttrs(entityId) {
    if (!this._hass || !entityId) return null;
    const state = this._hass.states[entityId];
    if (!state) return null;
    return state.attributes || {};
  }

  _mergedAttrs(station) {
    const merged = { ...(this._entityAttrs(station.entity) || {}) };
    for (const extra of station.extraEntities || []) {
      Object.assign(merged, this._entityAttrs(extra) || {});
    }
    return merged;
  }

  _statusFor(station) {
    const attrs = this._mergedAttrs(station);
    if (!attrs || Object.keys(attrs).length === 0) return "bad";
    const hasNull = Object.values(attrs).some((v) => v === null || v === undefined);

    if (station.id === "ups" && attrs.status) {
      if (UPS_OK_STATES.includes(attrs.status)) return "ok";
      if (UPS_WARN_STATES.includes(attrs.status)) return "warn";
      return "bad";
    }
    if (station.id === "router" && attrs.isp_active) {
      return ROUTER_PRIMARY_ISP.includes(attrs.isp_active) ? "ok" : "warn";
    }
    if (station.id === "cloudflare_tunnel" && attrs.tunnel_status) {
      if (attrs.tunnel_status === "healthy") return "ok";
      if (attrs.tunnel_status === "degraded" || attrs.tunnel_status === "inactive") return "warn";
      return "bad";
    }
    if (station.id === "internet") {
      return attrs.reachable === false ? "bad" : "ok";
    }
    return hasNull ? "bad" : "ok";
  }

  // ---- rendering (called every hass update) ----------------------------
  _render() {
    if (!this._built || !this._hass) return;

    for (const s of STATIONS) {
      const circle = this.shadowRoot.getElementById(`circle-${s.id}`);
      if (!circle) continue;
      const cls = this._statusFor(s);
      circle.setAttribute("stroke", cls === "bad" ? "#f85149" : "var(--card-background-color, #131417)");
    }

    const internetAttrs = this._entityAttrs("sensor.network_internet");
    const internetDown = internetAttrs && internetAttrs.reachable === false;
    this.shadowRoot.querySelectorAll(".cloud-shape").forEach((el) => {
      el.setAttribute("fill", internetDown ? INTERNET_DOWN_COLOR : CLOUD_NORMAL_COLOR);
    });

    this._updateTimestampText();
  }

  _updateTimestampText() {
    if (!this._hass || !this._updatedTextEl) return;
    // "Updated" = most recent last_updated across all our entities --
    // native HA timestamps, no custom generated_at field needed.
    let latest = null;
    for (const s of STATIONS) {
      const state = this._hass.states[s.entity];
      if (state && state.last_updated) {
        const d = new Date(state.last_updated);
        if (!latest || d > latest) latest = d;
      }
    }
    this._updatedTextEl.textContent = `Updated: ${relativeTime(latest)}`;
  }

  // ---- tooltip -----------------------------------------------------
  _showTooltip(evt, station) {
    const attrs = station.id === "internet"
      ? (this._entityAttrs("sensor.network_internet") || {})
      : this._mergedAttrs(station);
    const cls = this._statusFor(station);

    const rows = Object.entries(attrs)
      .map(([k, v]) => {
        if (k === "last_boot" && v) {
          return `<div class="metric-row"><span>uptime</span><span class="v">${formatDuration(new Date(v))}</span></div>`;
        }
        if (typeof v === "string" && v.includes("\n")) {
          const items = v.split("\n").map((line) => `<div class="metric-list-item">${line}</div>`).join("");
          return `<div class="metric-block"><div class="metric-label">${fmtLabel(k)}</div>${items}</div>`;
        }
        return `<div class="metric-row"><span>${fmtLabel(k)}</span><span class="v">${v === null || v === undefined ? "—" : v}</span></div>`;
      })
      .join("");

    this._tooltip.innerHTML = `
      <div class="tooltip-title"><span class="status-dot ${cls}"></span>${station.label}</div>
      ${rows || '<div class="metric-row"><span>no data</span></div>'}
    `;
    this._tooltip.style.display = "block";
    this._tooltip.style.left = "-9999px";
    this._tooltip.style.top = "-9999px";
    const rect = this._tooltip.getBoundingClientRect();

    let left = evt.clientX + 16;
    let top = evt.clientY + 16;
    if (left + rect.width > window.innerWidth) left = evt.clientX - rect.width - 16;
    if (top + rect.height > window.innerHeight) top = evt.clientY - rect.height - 16;
    left = Math.max(4, left);
    top = Math.max(4, top);

    this._tooltip.style.left = `${left}px`;
    this._tooltip.style.top = `${top}px`;
  }

  _hideTooltip() {
    if (this._tooltip) this._tooltip.style.display = "none";
  }
}

customElements.define("netinfo-topology-card", NetinfoTopologyCard);

// Registers with HA's card picker UI (optional, but nice to have)
window.customCards = window.customCards || [];
window.customCards.push({
  type: "netinfo-topology-card",
  name: "Netinfo Topology Map",
  description: "Subway-map style network topology, sourced from netinfo-monitor's sensor.network_* entities.",
});
