#!/usr/bin/env python3
"""Guided launcher: install deps, log in (all Pages + IG), register with Claude Desktop."""

import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

import credentials

HERE = Path(__file__).resolve().parent
SERVER_PY = HERE / "server.py"
REQS = HERE / "requirements.txt"


def _hr(t):
    print("\n" + "=" * 60 + f"\n{t}\n" + "=" * 60)


def _ask(prompt, default=""):
    return input(f"{prompt}{(' [' + default + ']') if default else ''}: ").strip() or default


def _yesno(prompt, default=True):
    v = input(f"{prompt} ({'Y/n' if default else 'y/N'}): ").strip().lower()
    return default if not v else v in ("y", "yes")


def step_dependencies():
    _hr("Step 1 of 4  ·  Dependencies")
    try:
        import httpx, mcp, pydantic  # noqa: F401
        print("Required packages already installed.")
        return
    except ImportError:
        pass
    if _yesno("Some packages are missing. Install them now with pip?", True):
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(REQS)])


def step_login():
    _hr("Step 2 of 4  ·  Meta app credentials")
    print("One-time Meta app: create at https://developers.facebook.com/, add 'Facebook Login',\n"
          "register redirect URI http://localhost:8765/callback, then copy App ID + Secret.\n")
    existing = credentials.accounts()
    if existing:
        print(f"Already connected: {len(existing)} Page(s).")
        if not _yesno("Log in again / reconnect?", False):
            return
    app_id = _ask("Meta App ID")
    app_secret = getpass.getpass("Meta App Secret (hidden): ").strip()
    port = _ask("Callback port", "8765")
    publishing = _yesno("Also enable POSTING/MODERATION (needs Meta App Review)?", False)
    if not app_id or not app_secret:
        sys.exit("App ID and App Secret are both required — aborting.")
    _hr("Step 3 of 4  ·  Log in with Facebook")
    print("A browser opens — approve access and SELECT EVERY Page you want, then return.\n")
    import oauth_login
    oauth_login.run_login(app_id=app_id, app_secret=app_secret, port=int(port), with_publishing=publishing)


def _client_config_path():
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))
        return Path(base) / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def step_register():
    _hr("Step 4 of 4  ·  Register with your MCP client")
    cfg_path = _client_config_path()
    print(f"Target config file: {cfg_path}")
    enable_pub = bool(credentials.load_credentials().get("granted_permissions") and
                      any(p.startswith("pages_manage") or p == "instagram_content_publish"
                          for p in credentials.load_credentials().get("granted_permissions", [])))
    if not _yesno("Register instagram in this config now?", True):
        entry = {"instagram": {"command": sys.executable, "args": [str(SERVER_PY)]}}
        if enable_pub:
            entry["instagram"]["env"] = {"META_ENABLE_PUBLISHING": "1"}
        print("\nAdd this to your client's mcpServers:\n" + json.dumps(entry, indent=2))
        return
    cfg = {}
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            backup = cfg_path.with_suffix(".json.bak")
            cfg_path.replace(backup)
            print(f"Existing config was not valid JSON; backed it up to {backup}")
    entry = {"command": sys.executable, "args": [str(SERVER_PY)]}
    if enable_pub:
        entry["env"] = {"META_ENABLE_PUBLISHING": "1"}
    cfg.setdefault("mcpServers", {})["instagram"] = entry
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print(f"Registered. Updated {cfg_path}\nRestart Claude Desktop to pick it up.")


def main():
    print("instagram-mcp launcher")
    try:
        step_dependencies()
        step_login()
        step_register()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
    except subprocess.CalledProcessError as e:
        sys.exit(f"\nA command failed (exit {e.returncode}).")
    _hr("All set")
    for a in credentials.accounts():
        print(f"  - {a.get('page_name')} ({a.get('fb_page_id')}) | IG: {a.get('ig_user_id') or 'none'}")
    print("\n  python server.py whoami   ·   python server.py logout   ·   python launcher.py")


if __name__ == "__main__":
    main()
