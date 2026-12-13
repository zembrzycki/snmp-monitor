# netinfo-monitor (snmp-monitor)

Dockerized Python network-monitoring tool: collectors write a flat JSON snapshot
(`web/data/status.json`), an SVG web dashboard renders it, and values are pushed
to Home Assistant as `sensor.network_*` entities (state `ok`/`unavailable`, metrics as attributes).

![netinfo-monitor dashboard mockup](docs/dashboard-mockup.svg)

*Topology map: each station is a monitored device, colored by status; hovering a station shows its live metrics (illustrative sample data shown).*

Collectors: RESTCONF (router, WLC), SNMP (UPS, Beacon WLC), Proxmox API, Arris scrape,
Cloudflare Tunnel, ping, Home Assistant pull. Router and WLC were migrated off SNMP to RESTCONF.

## Setup
1. `cp secrets.yaml.example secrets.yaml` and fill in real values (never commit it).
2. Edit `config.yaml` for your devices.
3. `docker compose up -d --build`

## Extras
- `extras/netinfo-topology-card.js` - HA Lovelace custom card
- `extras/homepage-services.yaml` - gethomepage.dev services using HA attributes

Archived snapshot: 2026-12-13.
