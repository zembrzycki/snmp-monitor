"""
Pulls specific entity states/attributes FROM Home Assistant, instead of
pushing to it. Used for data that already exists inside HA via its own
integrations (System Monitor CPU/memory/disk, HA Core/OS/Supervisor
update status, the Cloudflare Tunnel integration, Watchman, ...) --
re-implementing those as separate collectors would just be duplicating
an integration HA already has. This one config-driven module covers all
of them: list the entities/attributes you want in config.yaml, no new
Python needed per HA integration you want to surface.
"""

import logging
import os
import sys

import requests

sys.path.insert(0, os.path.dirname(__file__))
from common import coerce_numeric  # noqa: E402

log = logging.getLogger("netinfo.ha_pull")

HTTP_TIMEOUT_SECONDS = 10


def poll_ha_pull(device: dict) -> dict:
    ha_url = device["ha_url"].rstrip("/")
    token = device["token"]
    metrics_cfg = device.get("metrics", {})

    # Fetch each distinct entity_id once, even if multiple metrics pull
    # different attributes off the same entity (e.g. two metrics both
    # reading update.home_assistant_core_update).
    entity_ids = sorted({spec["entity"] for spec in metrics_cfg.values()})
    fetched = {}
    headers = {"Authorization": f"Bearer {token}"}
    for entity_id in entity_ids:
        try:
            resp = requests.get(
                f"{ha_url}/api/states/{entity_id}", headers=headers, timeout=HTTP_TIMEOUT_SECONDS
            )
            resp.raise_for_status()
            fetched[entity_id] = resp.json()
        except Exception as exc:
            log.warning("HA pull failed for %s: %s", entity_id, exc)
            fetched[entity_id] = None

    out = {}
    for metric_name, spec in metrics_cfg.items():
        entity_id = spec["entity"]
        data = fetched.get(entity_id)
        if data is None:
            out[metric_name] = None
            continue
        if "attribute" in spec:
            value = data.get("attributes", {}).get(spec["attribute"])
        else:
            value = data.get("state")
        out[metric_name] = coerce_numeric(value)

    return out
