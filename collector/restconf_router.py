"""
RESTCONF collector for the router -- full replacement for the SNMP-based
router device. Every metric here was verified against real payloads
from this exact router before being wired in, same discipline as every
other collector in this project.

Models used, all confirmed via real device output:
  - ietf-routing:routing-state -- the live RIB; finds the actual active
    0.0.0.0/0 route and its outgoing interface (replaces the old
    IP-SLA-heuristic isp_active OID with a read of the real routing
    decision)
  - Cisco-IOS-XE-interfaces-oper:interfaces -- WAN interface's public IP
    and pre-computed rx/tx rate (rx-kbps/tx-kbps), replacing both the
    external ipify.org call and the SNMP locIfInBitsSec/locIfOutBitsSec
    OIDs
  - Cisco-IOS-XE-device-hardware-oper:device-hardware-data -- uptime
    (computed from current-time minus boot-time, both in the same
    response) and a more precise IOS version than the bare
    Cisco-IOS-XE-native:native/version leaf gives
  - Cisco-IOS-XE-cellwan-oper:cellwan-oper-data -- cellular RSSI, matched
    by interface name (this model's leaf is literally named "radio-rssi"
    per its own YANG description)
  - Cisco-IOS-XE-environment-oper:environment-sensors -- CPU temperature,
    found via a real "Temp: CPU" named sensor (found only after
    discovering this model through the device's own ietf-yang-library
    inventory -- the netconf-state/capabilities endpoint doesn't list it
    at all, same blind spot as the WLC investigation earlier)
"""

import logging
import re
from datetime import datetime

import requests

log = logging.getLogger("netinfo.restconf_router")

HTTP_TIMEOUT_SECONDS = 15
RESTCONF_HEADERS = {"Accept": "application/yang-data+json"}


def _restconf_get(host, path, username, password, verify_ssl):
    url = f"https://{host}/restconf/data/{path}"
    resp = requests.get(
        url, auth=(username, password), headers=RESTCONF_HEADERS,
        timeout=HTTP_TIMEOUT_SECONDS, verify=verify_ssl,
    )
    resp.raise_for_status()
    return resp.json()


def poll_restconf_router(device: dict) -> dict:
    host = device["host"]
    username = device["username"]
    password = device["password"]
    verify_ssl = device.get("verify_ssl", True)
    wan_interface = device.get("wan_interface", "GigabitEthernet0/0/0")
    cellular_interface = device.get("cellular_interface", "Cellular0/2/0")
    temp_sensor_name = device.get("temp_sensor_name", "Temp: CPU")
    isp_labels = device.get("isp_labels", {})
    out = {}

    # ---- Active WAN path, read from the live RIB ----
    try:
        data = _restconf_get(host, "ietf-routing:routing-state", username, password, verify_ssl)
        active_interface = None
        for inst in data.get("ietf-routing:routing-state", {}).get("routing-instance", []):
            for rib in inst.get("ribs", {}).get("rib", []):
                if rib.get("name") != "ipv4-default":
                    continue
                for route in rib.get("routes", {}).get("route", []):
                    if route.get("destination-prefix") == "0.0.0.0/0":
                        active_interface = route.get("next-hop", {}).get("outgoing-interface")
        out["wan_active_interface"] = active_interface
        out["isp_active"] = isp_labels.get(active_interface, active_interface)
    except Exception as exc:
        log.warning("RESTCONF routing-state pull failed: %s", exc)
        out["wan_active_interface"] = None
        out["isp_active"] = None

    # ---- Public IP + live traffic rate, from the WAN interface's own operational data ----
    try:
        encoded_if = wan_interface.replace("/", "%2F")
        data = _restconf_get(
            host, f"Cisco-IOS-XE-interfaces-oper:interfaces/interface={encoded_if}",
            username, password, verify_ssl,
        )
        entries = data.get("Cisco-IOS-XE-interfaces-oper:interface", [])
        if entries:
            stats = entries[0].get("statistics", {})
            out["public_ip"] = entries[0].get("ipv4")
            rx_kbps = stats.get("rx-kbps")
            tx_kbps = stats.get("tx-kbps")
            out["inbound_mbps"] = round(int(rx_kbps) / 1000, 2) if rx_kbps is not None else None
            out["outbound_mbps"] = round(int(tx_kbps) / 1000, 2) if tx_kbps is not None else None
        else:
            out["public_ip"] = None
            out["inbound_mbps"] = None
            out["outbound_mbps"] = None
    except Exception as exc:
        log.warning("RESTCONF interface pull failed: %s", exc)
        out["public_ip"] = None
        out["inbound_mbps"] = None
        out["outbound_mbps"] = None

    # ---- Uptime + precise IOS version, both from the same response ----
    try:
        data = _restconf_get(
            host, "Cisco-IOS-XE-device-hardware-oper:device-hardware-data",
            username, password, verify_ssl,
        )
        sys_data = (
            data.get("Cisco-IOS-XE-device-hardware-oper:device-hardware-data", {})
            .get("device-hardware", {})
            .get("device-system-data", {})
        )
        current_time = sys_data.get("current-time")
        boot_time = sys_data.get("boot-time")
        if current_time and boot_time:
            delta_seconds = (
                datetime.fromisoformat(current_time) - datetime.fromisoformat(boot_time)
            ).total_seconds()
            out["uptime_days"] = int(delta_seconds / 86400)  # truncated, matching every other uptime_days
        else:
            out["uptime_days"] = None

        version_string = sys_data.get("software-version", "")
        match = re.search(r"Version\s+([\d.]+)", version_string)
        out["ios_version"] = match.group(1) if match else None
    except Exception as exc:
        log.warning("RESTCONF device-hardware-data pull failed: %s", exc)
        out["uptime_days"] = None
        out["ios_version"] = None

    # ---- Cellular RSSI ----
    try:
        data = _restconf_get(host, "Cisco-IOS-XE-cellwan-oper:cellwan-oper-data", username, password, verify_ssl)
        radios = data.get("Cisco-IOS-XE-cellwan-oper:cellwan-oper-data", {}).get("cellwan-radio", [])
        match = next((r for r in radios if r.get("cellular-interface") == cellular_interface), None)
        out["cellular_rssi_db"] = match.get("radio-rssi") if match else None
    except Exception as exc:
        log.warning("RESTCONF cellwan-oper pull failed: %s", exc)
        out["cellular_rssi_db"] = None

    # ---- CPU temperature ----
    try:
        data = _restconf_get(
            host, "Cisco-IOS-XE-environment-oper:environment-sensors",
            username, password, verify_ssl,
        )
        sensors = data.get("Cisco-IOS-XE-environment-oper:environment-sensors", {}).get("environment-sensor", [])
        match = next((s for s in sensors if s.get("name") == temp_sensor_name), None)
        if match and match.get("sensor-units") == "celsius":
            out["temp_f"] = round((match["current-reading"] * 9 / 5) + 32, 1)
        else:
            out["temp_f"] = None
    except Exception as exc:
        log.warning("RESTCONF environment-sensors pull failed: %s", exc)
        out["temp_f"] = None

    return out
