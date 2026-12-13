"""
Proxmox VE API collector -- pulls per-VM/container status (running/stopped,
CPU%) directly from the Proxmox API, rather than through Home Assistant's
Proxmox VE integration. Auto-discovers the node name via /nodes instead of
requiring it in config.yaml, since it's something the API already knows.

Auth: Proxmox API tokens, not username/password. Header format is
"PVEAPIToken=<user>@<realm>!<tokenid>=<secret>" -- notably NOT a Bearer
token despite being token-based auth; this is Proxmox's own scheme.
"""

import logging
import re

import requests
import urllib3

log = logging.getLogger("netinfo.proxmox")

HTTP_TIMEOUT_SECONDS = 10


def _safe_name(name: str, vmid) -> str:
    base = name or f"vmid{vmid}"
    return re.sub(r"\W+", "_", base.strip().lower()).strip("_")


def poll_proxmox_api(device: dict) -> dict:
    host = device["host"]
    port = device.get("port", 8006)
    token_id = device["token_id"]
    token_secret = device["token_secret"]
    verify_ssl = device.get("verify_ssl", True)

    if not verify_ssl:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    base = f"https://{host}:{port}/api2/json"
    headers = {"Authorization": f"PVEAPIToken={token_id}={token_secret}"}

    def _get(path):
        resp = requests.get(f"{base}{path}", headers=headers, timeout=HTTP_TIMEOUT_SECONDS, verify=verify_ssl)
        resp.raise_for_status()
        return resp.json().get("data", [])

    try:
        nodes = [n["node"] for n in _get("/nodes")]
    except Exception as exc:
        log.warning("Proxmox API: failed to list nodes: %s", exc)
        return {}

    out = {}
    for node in nodes:
        for kind, path in (("vm", "qemu"), ("ct", "lxc")):
            try:
                items = _get(f"/nodes/{node}/{path}")
            except Exception as exc:
                log.warning("Proxmox API: failed to list %s on node %s: %s", path, node, exc)
                continue
            for item in items:
                vmid = item.get("vmid")
                prefix = f"{kind}_{vmid}_{_safe_name(item.get('name'), vmid)}"
                out[f"{prefix}_status"] = item.get("status")
                if item.get("status") == "running" and item.get("cpu") is not None:
                    out[f"{prefix}_cpu_percent"] = round(item["cpu"] * 100, 1)

    return out
