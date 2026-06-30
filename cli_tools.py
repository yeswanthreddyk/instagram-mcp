#!/usr/bin/env python3
"""whoami / logout commands for meta-social-mcp."""

import argparse
import datetime as _dt
import os
import sys
from typing import List, Optional

import httpx

import credentials

GRAPH = "https://graph.facebook.com/" + (os.environ.get("META_GRAPH_VERSION", "").strip() or "v19.0")


def _token_expiry_note() -> Optional[str]:
    data = credentials.load_credentials()
    obtained = data.get("token_obtained_at")
    ttl = data.get("user_token_expires_in")
    if not obtained or not ttl:
        return None
    expiry = _dt.datetime.fromtimestamp(obtained + ttl)
    days = (expiry - _dt.datetime.now()).days
    state = "EXPIRED" if days < 0 else f"~{days} days left"
    return f"user token expires {expiry:%Y-%m-%d} ({state}); Page tokens stay valid while it does"


def run_whoami(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="server.py whoami", description="Show connected accounts.")
    parser.add_argument("--no-verify", action="store_true", help="Skip the live Graph API token check.")
    args = parser.parse_args(argv)

    env_token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()
    accs = credentials.accounts()
    if not accs and not env_token:
        print("Not logged in. Run `python server.py login`.")
        print(f"(No credentials file at {credentials.store_path()} and no env token set.)")
        return

    print("meta-social-mcp — connected accounts")
    print(f"  Credentials file: {credentials.store_path()}")
    note = _token_expiry_note()
    if note:
        print(f"  Token status: {note}")
    perms = credentials.load_credentials().get("granted_permissions")
    if perms:
        print(f"  Permissions: {', '.join(perms)}")
    if env_token:
        print("  NOTE: META_PAGE_ACCESS_TOKEN is set and overrides per-account tokens for every request.")
    for i, a in enumerate(accs):
        tag = "  (default)" if i == 0 else ""
        print(f"  - {a.get('page_name')} ({a.get('fb_page_id')}) | IG: {a.get('ig_user_id') or 'no IG linked'}{tag}")

    if args.no_verify:
        return
    print("\nVerifying token(s) against the Graph API...")
    try:
        with httpx.Client(timeout=20.0) as client:
            if env_token:
                _verify_one(client, "env token", env_token)
            else:
                for a in accs:
                    _verify_one(client, a.get("page_name") or a.get("fb_page_id"), a.get("access_token"))
    except httpx.RequestError as e:
        print(f"  Could not reach the Graph API: {e}")
        sys.exit(1)


def _verify_one(client, label, token):
    if not token:
        print(f"  - {label}: no token stored"); return
    try:
        resp = client.get(f"{GRAPH}/me", params={"fields": "id,name", "access_token": token})
        resp.raise_for_status()
        me = resp.json()
        print(f"  - {label}: OK ({me.get('name')} / {me.get('id')})")
    except httpx.HTTPStatusError as e:
        msg = ""
        try:
            msg = e.response.json().get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            msg = e.response.text[:120]
        print(f"  - {label}: INVALID/expired (HTTP {e.response.status_code}) {msg}")


def run_logout(argv: Optional[List[str]] = None) -> None:
    argparse.ArgumentParser(prog="server.py logout").parse_args(argv)
    path = credentials.store_path()
    if credentials.clear_credentials():
        print(f"Logged out — removed {path}")
    else:
        print(f"Nothing to remove — no credentials file at {path}")
    if os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip():
        print("Note: META_PAGE_ACCESS_TOKEN is still set in the environment.")
