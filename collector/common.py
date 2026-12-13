"""Shared helpers: config loading (with !secret resolution) and atomic JSON writes."""

import json
import os

import yaml


def load_config(config_path: str, secrets_path: str) -> dict:
    secrets = {}
    if os.path.exists(secrets_path):
        with open(secrets_path) as f:
            secrets = yaml.safe_load(f) or {}

    class SecretLoader(yaml.SafeLoader):
        pass

    def _secret_constructor(loader, node):
        key = loader.construct_scalar(node)
        if key not in secrets:
            raise KeyError(
                f"secret '{key}' referenced in {config_path} but not found in {secrets_path}"
            )
        return secrets[key]

    SecretLoader.add_constructor("!secret", _secret_constructor)

    with open(config_path) as f:
        return yaml.load(f, Loader=SecretLoader)


def atomic_write_json(path: str, data: dict) -> None:
    """Write via temp file + os.replace so readers never see a partial file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp_path, path)


def coerce_numeric(raw):
    """Best-effort turn a string into int/float; pass through anything that isn't numeric."""
    if raw is None or isinstance(raw, (int, float)):
        return raw
    try:
        num = float(raw)
        return int(num) if num.is_integer() else num
    except (ValueError, TypeError):
        return raw
