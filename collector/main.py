"""
netinfo-monitor collector.

Loop: read config.yaml -> poll every configured device -> write one flat
JSON file the web UI reads -> optionally push each metric into Home
Assistant as a sensor via the REST API.

No database, no historical retention -- each poll cycle overwrites the
flat file with the latest snapshot, by design.
"""

import logging
import os
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(__file__))
from common import atomic_write_json, load_config  # noqa: E402
from snmp_device import poll_snmp_device  # noqa: E402
from arris_scrape import poll_arris  # noqa: E402
from ping_check import poll_ping  # noqa: E402
from ha_pull import poll_ha_pull  # noqa: E402
from cloudflare_tunnel import poll_cloudflare_tunnel  # noqa: E402
from proxmox_api import poll_proxmox_api  # noqa: E402
from restconf_wlc import poll_restconf_wlc  # noqa: E402
from restconf_router import poll_restconf_router  # noqa: E402

# ---- configurable variables -------------------------------------------------
CONFIG_PATH = os.environ.get("CONFIG_PATH", "/app/config.yaml")
SECRETS_PATH = os.environ.get("SECRETS_PATH", "/app/secrets.yaml")
DATA_PATH = os.environ.get("DATA_PATH", "/app/web/data/status.json")
HA_TIMEOUT_SECONDS = 10
# ------------------------------------------------------------------------------

log = logging.getLogger("netinfo.main")

COLLECTORS = {
    "snmp": poll_snmp_device,
    "scrape": poll_arris,
    "ping": poll_ping,
    "ha_pull": poll_ha_pull,
    "cloudflare_tunnel": poll_cloudflare_tunnel,
    "proxmox_api": poll_proxmox_api,
    "restconf_wlc": poll_restconf_wlc,
    "restconf_router": poll_restconf_router,
}


def push_to_ha(ha_url: str, ha_token: str, entity_id: str, state, attributes: dict) -> None:
    try:
        resp = requests.post(
            f"{ha_url.rstrip('/')}/api/states/{entity_id}",
            headers={
                "Authorization": f"Bearer {ha_token}",
                "Content-Type": "application/json",
            },
            json={"state": state, "attributes": attributes},
            timeout=HA_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
    except Exception as exc:
        log.warning("HA push failed for %s: %s", entity_id, exc)


def run_once(config: dict) -> dict:
    ha_cfg = config.get("home_assistant", {})
    ha_enabled = ha_cfg.get("enabled", False)
    ha_url = ha_cfg.get("url")
    ha_token = ha_cfg.get("token")

    snapshot = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "devices": {},
    }

    for device in config.get("devices", []):
        device_id = device.get("id", "unknown")
        collector = COLLECTORS.get(device.get("type"))
        if collector is None:
            log.warning("device '%s' has unknown type '%s' -- skipping", device_id, device.get("type"))
            continue

        # Single source of truth for HA connection details: any ha_pull
        # device inherits from the top-level home_assistant: section
        # unless it explicitly sets its own ha_url/token. Previously each
        # ha_pull device needed its own redundant copy -- easy to edit one
        # and forget the other, which is exactly what happened.
        if device.get("type") == "ha_pull":
            device.setdefault("ha_url", ha_url)
            device.setdefault("token", ha_token)

        try:
            metrics = collector(device)
        except Exception:
            log.exception("collector crashed for device '%s'", device_id)
            metrics = {}

        snapshot["devices"][device_id] = metrics

        if ha_enabled and ha_url and ha_token:
            # One entity per device (not per metric) -- all OIDs/fields land
            # as attributes on a single sensor, matching the shape of the
            # existing sensor.r01 entity: state is a simple glance-able
            # value, the real data lives in attributes.
            entity_id = f"sensor.network_{device_id}"
            attributes = {k: v for k, v in metrics.items() if not k.startswith("_")}
            has_data = any(v is not None for v in attributes.values())
            attributes["friendly_name"] = device_id
            state = "ok" if has_data else "unavailable"
            push_to_ha(ha_url, ha_token, entity_id, state, attributes)

    return snapshot


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("netinfo-monitor collector starting")

    while True:
        cycle_start = time.time()
        try:
            config = load_config(CONFIG_PATH, SECRETS_PATH)
        except Exception:
            log.exception("failed to load config -- retrying in 30s")
            time.sleep(30)
            continue

        poll_interval = config.get("poll_interval_seconds", 60)

        try:
            snapshot = run_once(config)
            atomic_write_json(DATA_PATH, snapshot)
            log.info("wrote snapshot for %d devices", len(snapshot["devices"]))
        except Exception:
            log.exception("collection cycle failed")

        elapsed = time.time() - cycle_start
        time.sleep(max(1.0, poll_interval - elapsed))


if __name__ == "__main__":
    main()
