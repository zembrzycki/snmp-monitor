"""
Direct Cloudflare API collector -- checks a named Cloudflare Tunnel's
health without going through Home Assistant. Uses Cloudflare's Tunnel
(cfd_tunnel) List endpoint, filtered to one tunnel by name.
"""

import logging

import requests

log = logging.getLogger("netinfo.cloudflare")

API_BASE = "https://api.cloudflare.com/client/v4"
HTTP_TIMEOUT_SECONDS = 10


def poll_cloudflare_tunnel(device: dict) -> dict:
    account_id = device["account_id"]
    api_token = device["api_token"]
    tunnel_name = device["tunnel_name"]

    url = f"{API_BASE}/accounts/{account_id}/cfd_tunnel"
    try:
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {api_token}"},
            params={"name": tunnel_name, "is_deleted": "false"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        log.warning("Cloudflare API call failed for tunnel '%s': %s", tunnel_name, exc)
        return {"tunnel_status": None, "tunnel_name": None}

    if not data.get("success"):
        log.warning("Cloudflare API returned success=false for '%s': %s", tunnel_name, data.get("errors"))
        return {"tunnel_status": None, "tunnel_name": None}

    results = data.get("result", [])
    # Cloudflare's ?name= filter should already narrow this to one tunnel,
    # but match exactly by name rather than trusting that blindly -- the
    # API's name filter behavior (exact vs. fuzzy) isn't something we can
    # verify from here.
    match = next((t for t in results if t.get("name") == tunnel_name), None)
    if match is None:
        log.warning("Cloudflare tunnel named '%s' not found (got %d result(s))", tunnel_name, len(results))
        return {"tunnel_status": None, "tunnel_name": None}

    return {
        "tunnel_status": match.get("status"),
        "tunnel_name": match.get("name"),
    }
