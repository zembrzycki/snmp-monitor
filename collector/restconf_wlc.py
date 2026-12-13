"""
RESTCONF collector for the Cisco Embedded Wireless Controller. Replaces
the SNMP-based wlc device -- SNMP on this platform has no native OIDs
for AP identity, channel, or client-count data (confirmed via extensive
dead-end testing: AIRESPACE-WIRELESS-MIB absent, entity-sensor table
empty, no association-count OID).

Pulls from Cisco-IOS-XE-wireless-access-point-oper, three containers:
  - capwap-data: AP identity (name -> IP)
  - radio-oper-data: per-radio band + 5GHz channel/width
  - radio-oper-stats: per-radio client count (aid-user-list) -- odd
    field name for what it actually holds, but confirmed against real
    data: summing it across all four radios (11+6+4+7=28) matched the
    client list (qos-client-data) having exactly 28 entries.

Scope deliberately trimmed per feedback after the first version: no
2.4GHz channel/width, no TX power/DCA/RRM data, no per-radio "oper"
state, no per-AP "state" -- all confirmed present in earlier testing
but not useful enough to keep in the output.
"""

import logging
import re

import requests

log = logging.getLogger("netinfo.restconf_wlc")

HTTP_TIMEOUT_SECONDS = 15
RESTCONF_HEADERS = {"Accept": "application/yang-data+json"}

BAND_LABELS = {
    "dot11-2-dot-4-ghz-band": "2g",
    "dot11-5-ghz-band": "5g",
    "dot11-6-ghz-band": "6g",
}


def _safe_name(name):
    return re.sub(r"\W+", "_", (name or "unknown").strip().lower()).strip("_")


def _restconf_get(host, path, username, password, verify_ssl):
    url = f"https://{host}/restconf/data/{path}"
    resp = requests.get(
        url, auth=(username, password), headers=RESTCONF_HEADERS,
        timeout=HTTP_TIMEOUT_SECONDS, verify=verify_ssl,
    )
    resp.raise_for_status()
    return resp.json()


def poll_restconf_wlc(device: dict) -> dict:
    host = device["host"]
    username = device["username"]
    password = device["password"]
    verify_ssl = device.get("verify_ssl", True)
    out = {}

    # ---- AP identity: name -> IP ----
    try:
        data = _restconf_get(
            host, "Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data/capwap-data",
            username, password, verify_ssl,
        )
        capwap_list = data.get("Cisco-IOS-XE-wireless-access-point-oper:capwap-data", [])
    except Exception as exc:
        log.warning("RESTCONF capwap-data pull failed: %s", exc)
        capwap_list = []

    mac_to_name = {}
    out["ap_count"] = len(capwap_list)
    for ap in capwap_list:
        safe = _safe_name(ap.get("name"))
        mac_to_name[ap.get("wtp-mac")] = safe
        out[f"{safe}_ip"] = ap.get("ip-addr")

    # ---- 5GHz channel / width only ----
    try:
        data = _restconf_get(
            host, "Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data/radio-oper-data",
            username, password, verify_ssl,
        )
        radio_list = data.get("Cisco-IOS-XE-wireless-access-point-oper:radio-oper-data", [])
    except Exception as exc:
        log.warning("RESTCONF radio-oper-data pull failed: %s", exc)
        radio_list = []

    slot_band = {}  # (mac, slot) -> (safe_ap_name, band) -- reused below for client counts
    for r in radio_list:
        mac = r.get("wtp-mac")
        slot = r.get("radio-slot-id")
        safe = mac_to_name.get(mac, _safe_name(mac))
        band = BAND_LABELS.get(r.get("current-active-band"), f"slot{slot}")
        slot_band[(mac, slot)] = (safe, band)

        if band == "5g":
            cfg = r.get("phy-ht-cfg", {}).get("cfg-data", {})
            out[f"{safe}_5g_channel"] = cfg.get("freq-string")
            out[f"{safe}_5g_width_mhz"] = cfg.get("chan-width")

    # ---- per-radio client counts ----
    try:
        data = _restconf_get(
            host, "Cisco-IOS-XE-wireless-access-point-oper:access-point-oper-data/radio-oper-stats",
            username, password, verify_ssl,
        )
        stats_list = data.get("Cisco-IOS-XE-wireless-access-point-oper:radio-oper-stats", [])
    except Exception as exc:
        log.warning("RESTCONF radio-oper-stats pull failed: %s", exc)
        stats_list = []

    total_clients = 0
    for s in stats_list:
        mac = s.get("ap-mac")
        slot = s.get("slot-id")
        safe, band = slot_band.get((mac, slot), (mac_to_name.get(mac, _safe_name(mac)), f"slot{slot}"))
        count = s.get("aid-user-list")
        if count is not None:
            out[f"{safe}_{band}_clients"] = count
            total_clients += count
    out["client_count"] = total_clients

    return out
