"""
Generic SNMP collector. Every SNMP-based device in config.yaml (router, WLC,
UPS, Proxmox, ...) is polled by this single module -- the OID list, any
value transform, and any status-code map live entirely in config.yaml.
Adding a new SNMP device means editing config.yaml, not writing Python.
"""

import ast
import logging
import operator
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(__file__))
from common import coerce_numeric  # noqa: E402

log = logging.getLogger("netinfo.snmp")

# --- restricted arithmetic evaluator for "transform" expressions -----------
# Only allows +, -, *, /, unary minus, numeric literals, and the name
# "value". Deliberately does NOT use eval() / exec() against arbitrary
# config content, even though config.yaml is a local, trusted file.
_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
}


def _safe_eval(expr: str, value: float) -> float:
    tree = ast.parse(expr, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
            return _ALLOWED_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_OPS:
            return _ALLOWED_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name) and node.id == "value":
            return value
        raise ValueError(f"disallowed expression in transform: {expr!r}")

    return _eval(tree)


def snmp_get(host: str, community: str, oid: str, version: str = "2c",
             timeout: int = 5, retries: int = 1):
    """Shell out to net-snmp's snmpget. Raises RuntimeError on failure."""
    cmd = [
        "snmpget", "-v", version, "-c", community,
        "-r", str(retries), "-t", str(timeout),
        # q = quiet, v = value only, t = print TimeTicks as a raw integer
        # (without "t", sysUpTime-style OIDs print as "95:8:43:25.00"
        # instead of a number -- confirmed against a live TimeTicks OID
        # after seeing exactly that garbled string in HA)
        "-Oqvt",
        host, oid,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    if result.returncode != 0:
        raise RuntimeError(
            f"snmpget failed for {oid} on {host}: {result.stderr.strip() or result.stdout.strip()}"
        )
    return result.stdout.strip().strip('"')


def snmp_walk(host: str, community: str, oid: str, version: str = "2c",
              timeout: int = 5, retries: int = 1):
    """Shell out to net-snmp's snmpwalk. Returns a list of string values
    (one per table row), stripped of quotes. Raises RuntimeError on failure."""
    cmd = [
        "snmpwalk", "-v", version, "-c", community,
        "-r", str(retries), "-t", str(timeout),
        "-Oqv",
        host, oid,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    if result.returncode != 0:
        raise RuntimeError(
            f"snmpwalk failed for {oid} on {host}: {result.stderr.strip() or result.stdout.strip()}"
        )
    return [line.strip().strip('"') for line in result.stdout.strip().splitlines() if line.strip()]


def _coerce_numeric(raw: str):
    return coerce_numeric(raw)


def poll_snmp_device(device: dict) -> dict:
    host = device["host"]
    community = device.get("community", "public")
    version = device.get("version", "2c")
    out = {}

    for metric_name, spec in device.get("metrics", {}).items():
        # Table walk: joins every row into one string value, and can also
        # emit a row-count metric under a second key (walk_count_as) --
        # e.g. one bsnAPName walk gives both the AP list and the AP count
        # from a single SNMP round trip.
        if "walk_oid" in spec:
            try:
                values = snmp_walk(host, community, spec["walk_oid"], version=version)
            except Exception as exc:
                log.warning("SNMP walk failed: %s.%s (%s): %s", device.get("id"), metric_name, spec["walk_oid"], exc)
                out[metric_name] = None
                if spec.get("walk_count_as"):
                    out[spec["walk_count_as"]] = None
                continue

            # Count first, list last -- so a table-walk metric with both a
            # count and a joined list always renders with the (usually
            # longer) list as the final row in the tooltip.
            if spec.get("walk_count_as"):
                out[spec["walk_count_as"]] = len(values)
            join_str = spec.get("walk_join", ", ")
            out[metric_name] = join_str.join(values) if values else "none"
            continue

        oid = spec["oid"]
        try:
            raw = snmp_get(host, community, oid, version=version)
        except Exception as exc:
            log.warning("SNMP get failed: %s.%s (%s): %s", device.get("id"), metric_name, oid, exc)
            out[metric_name] = None
            continue

        value = _coerce_numeric(raw)

        if "map" in spec and isinstance(value, (int, float)):
            mapping = spec["map"]
            value = mapping.get(int(value), mapping.get("default", value))
        elif "transform" in spec and isinstance(value, (int, float)):
            try:
                computed = _safe_eval(spec["transform"], value)
                if spec.get("truncate"):
                    value = int(computed)  # truncates toward zero, not round-to-nearest
                else:
                    value = round(computed, spec.get("round_digits", 2))
            except Exception as exc:
                log.warning("transform failed for %s.%s: %s", device.get("id"), metric_name, exc)

        out[metric_name] = value

    return out
