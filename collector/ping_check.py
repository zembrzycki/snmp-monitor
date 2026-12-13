"""
ICMP reachability collector. Used for the "is the Internet up at all"
check (ping 8.8.8.8), but generic enough for any host you want a simple
up/down + latency reading on -- just add a "type: ping" device in
config.yaml.

Optionally also reports the router's public IP via api.ipify.org, a
service built specifically for this (plain-text response, no API key,
widely used for exactly this purpose) -- opt in with
check_public_ip: true on the device.
"""

import logging
import re
import subprocess

import requests

log = logging.getLogger("netinfo.ping")

_LATENCY_RE = re.compile(r"time[=<]([\d.]+)")
PUBLIC_IP_SERVICE_URL = "https://api.ipify.org"
PUBLIC_IP_TIMEOUT_SECONDS = 5


def poll_ping(device: dict) -> dict:
    host = device["host"]
    timeout = device.get("timeout_seconds", 2)

    cmd = ["ping", "-c", "1", "-W", str(timeout), host]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 3)
    except Exception as exc:
        log.warning("ping failed to run for %s: %s", host, exc)
        return {"reachable": False, "latency_ms": None}

    reachable = result.returncode == 0
    latency_ms = None
    if reachable:
        match = _LATENCY_RE.search(result.stdout)
        if match:
            latency_ms = float(match.group(1))

    out = {"reachable": reachable, "latency_ms": latency_ms}

    if device.get("check_public_ip", False):
        # Only bother if we already know we're online -- an offline
        # network can't reach an external IP-check service either, so
        # this would just be a guaranteed-to-fail extra call.
        if reachable:
            try:
                resp = requests.get(PUBLIC_IP_SERVICE_URL, timeout=PUBLIC_IP_TIMEOUT_SECONDS)
                resp.raise_for_status()
                out["public_ip"] = resp.text.strip()
            except Exception as exc:
                log.warning("public IP lookup failed: %s", exc)
                out["public_ip"] = None
        else:
            out["public_ip"] = None

    return out
