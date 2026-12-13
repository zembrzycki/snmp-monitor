"""
Arris SB6183 collector. Screen-scrapes the modem's local status pages,
using the same CSS selectors already proven working against RgSwInfo.asp
and RgConnect.asp. This is its own module (rather than folded into the
generic SNMP module) because the mechanism is genuinely different:
HTTP GET + HTML parse, not an SNMP GET.
"""

import logging

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("netinfo.arris")


def poll_arris(device: dict) -> dict:
    out = {}
    for page in device.get("pages", []):
        url = page["url"]
        timeout = page.get("timeout", 10)
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
        except Exception as exc:
            log.warning("Arris scrape failed for %s: %s", url, exc)
            for field_name in page.get("fields", {}):
                out[field_name] = None
            continue

        soup = BeautifulSoup(resp.text, "lxml")
        for field_name, spec in page.get("fields", {}).items():
            el = soup.select_one(spec["select"])
            if el is None:
                log.warning("selector matched nothing: %s (%s)", spec["select"], url)
                out[field_name] = None
                continue
            text = el.get_text(strip=True)
            if spec.get("split_first_word") and text:
                text = text.split(" ")[0]
            out[field_name] = text
    return out
