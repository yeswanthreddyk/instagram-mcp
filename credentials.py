#!/usr/bin/env python3
"""Credential store for meta-social-mcp (multi-account aware)."""

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional


def store_path() -> Path:
    override = os.environ.get("META_SOCIAL_CREDENTIALS", "").strip()
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME", "").strip() or str(Path.home() / ".config")
    return Path(base) / "meta-social-mcp" / "credentials.json"


def load_credentials() -> Dict[str, Any]:
    path = store_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def save_credentials(data: Dict[str, Any]) -> Path:
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def resolve(env_var: str, store_key: str) -> Optional[str]:
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return env_val
    stored = load_credentials().get(store_key)
    if stored:
        return str(stored).strip()
    return None


def accounts() -> List[Dict[str, Any]]:
    data = load_credentials()
    accs = data.get("accounts")
    if isinstance(accs, list) and accs:
        return accs
    if data.get("access_token"):
        return [{
            "fb_page_id": data.get("fb_page_id"),
            "page_name": data.get("page_name"),
            "access_token": data.get("access_token"),
            "ig_user_id": data.get("ig_user_id"),
        }]
    return []


def default_ig_user_id() -> Optional[str]:
    accs = accounts()
    return accs[0].get("ig_user_id") if accs else None


def clear_credentials() -> bool:
    path = store_path()
    if path.exists():
        path.unlink()
        return True
    return False
