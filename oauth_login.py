#!/usr/bin/env python3
"""Browser 'Log in with Facebook' flow — connects EVERY Page you manage at once."""

import argparse
import http.server
import os
import sys
import threading
import time
import urllib.parse
import webbrowser
from typing import List, Optional, Set

import httpx

import credentials

GRAPH = "https://graph.facebook.com/" + (os.environ.get("META_GRAPH_VERSION", "").strip() or "v19.0")
DIALOG = "https://www.facebook.com/" + (os.environ.get("META_GRAPH_VERSION", "").strip() or "v19.0") + "/dialog/oauth"
READ_SCOPES = ["pages_show_list", "pages_read_engagement", "read_insights", "instagram_basic", "instagram_manage_insights", "business_management"]
PUBLISH_SCOPES = ["pages_manage_posts", "pages_manage_engagement", "instagram_content_publish", "instagram_manage_comments"]


def _build_auth_url(app_id, redirect_uri, scopes, state):
    return DIALOG + "?" + urllib.parse.urlencode(
        {"client_id": app_id, "redirect_uri": redirect_uri, "state": state, "response_type": "code", "scope": ",".join(scopes)})


def _capture_code(redirect_uri, port, timeout=300):
    holder, done = {}, threading.Event()

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != urllib.parse.urlparse(redirect_uri).path:
                self.send_response(404); self.end_headers(); return
            q = urllib.parse.parse_qs(parsed.query)
            holder["code"] = (q.get("code") or [None])[0]
            holder["state"] = (q.get("state") or [None])[0]
            holder["error"] = (q.get("error_description") or q.get("error") or [None])[0]
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            msg = "Login complete. You can close this tab and return to the terminal." if holder.get("code") else f"Login failed: {holder.get('error')}"
            self.wfile.write(f"<html><body style='font-family:sans-serif;padding:2rem'><h2>{msg}</h2></body></html>".encode("utf-8"))
            done.set()

    httpd = http.server.HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        if not done.wait(timeout=timeout):
            holder["error"] = "timed out waiting for login"
    finally:
        httpd.shutdown()
    return holder


def _no_pages_message(granted: Set[str]) -> str:
    lines = ["Error: no Facebook Pages were returned for this account."]
    if "pages_show_list" not in granted:
        lines.append("  - 'pages_show_list' was NOT granted. Keep it enabled AND tick your Page(s) on the consent screen.")
    else:
        lines.append("  - 'pages_show_list' was granted but no Page was attached. Tick your Page(s) in the 'Pages' step.")
    lines.append("  - Confirm you are an admin (Full control) of the Page(s).")
    if "business_management" not in granted:
        lines.append("  - For Business-Portfolio Pages, also grant 'business_management'.")
    lines.append(f"\n  Permissions granted: {', '.join(sorted(granted)) or '(none)'}")
    return "\n".join(lines)


def _account(p):
    return {"fb_page_id": p.get("id"), "page_name": p.get("name"), "access_token": p.get("access_token"),
            "ig_user_id": (p.get("instagram_business_account") or {}).get("id")}


def run_login(app_id=None, app_secret=None, port=8765, page_id=None, with_publishing=False, scopes=None):
    app_id = (app_id or os.environ.get("FB_APP_ID", "")).strip()
    app_secret = (app_secret or os.environ.get("FB_APP_SECRET", "")).strip()
    if not app_id or not app_secret:
        sys.exit("Error: a Meta app ID and secret are required (pass --app-id/--app-secret or set FB_APP_ID/FB_APP_SECRET).\n"
                 f"Register http://localhost:{port}/callback as an OAuth redirect URI in the app's Facebook Login settings.")
    redirect_uri = f"http://localhost:{port}/callback"
    scopes = scopes or (READ_SCOPES + (PUBLISH_SCOPES if with_publishing else []))
    state = os.urandom(16).hex()
    auth_url = _build_auth_url(app_id, redirect_uri, scopes, state)

    print("Opening your browser to log in with Facebook...")
    print("On the consent screen, SELECT EVERY Page you want to connect in the 'Pages' step.")
    if with_publishing:
        print("(Publishing permissions requested — these require Meta App Review to work for non-admins.)")
    print(f"If the browser does not open automatically, visit:\n{auth_url}\n")
    try:
        webbrowser.open(auth_url)
    except Exception:  # noqa: BLE001
        pass

    result = _capture_code(redirect_uri, port)
    if result.get("error") or not result.get("code"):
        sys.exit(f"Error: login did not complete: {result.get('error') or 'no authorization code returned'}")
    if result.get("state") != state:
        sys.exit("Error: OAuth state mismatch — aborting (possible CSRF).")

    code = result["code"]
    granted: Set[str] = set()
    try:
        with httpx.Client(timeout=30.0) as client:
            short = client.get(f"{GRAPH}/oauth/access_token",
                               params={"client_id": app_id, "client_secret": app_secret, "redirect_uri": redirect_uri, "code": code})
            short.raise_for_status()
            short_token = short.json()["access_token"]
            longed = client.get(f"{GRAPH}/oauth/access_token",
                                params={"grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": app_secret, "fb_exchange_token": short_token})
            longed.raise_for_status()
            lj = longed.json()
            user_token, expires_in = lj["access_token"], lj.get("expires_in")
            try:
                pr = client.get(f"{GRAPH}/me/permissions", params={"access_token": user_token})
                pr.raise_for_status()
                granted = {p["permission"] for p in pr.json().get("data", []) if p.get("status") == "granted"}
            except httpx.HTTPError:
                granted = set()
            pages, url, params = [], f"{GRAPH}/me/accounts", {"fields": "name,access_token,instagram_business_account", "access_token": user_token, "limit": 100}
            while True:
                resp = client.get(url, params=params)
                resp.raise_for_status()
                body = resp.json()
                pages.extend(body.get("data", []))
                nxt = (body.get("paging") or {}).get("next")
                if not nxt:
                    break
                url, params = nxt, None
    except httpx.HTTPStatusError as e:
        msg = ""
        try:
            msg = e.response.json().get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            msg = e.response.text[:300]
        sys.exit(f"Error: token exchange failed (HTTP {e.response.status_code}): {msg}")
    except httpx.RequestError as e:
        sys.exit(f"Error: network failure during token exchange: {e}")

    if not pages:
        sys.exit(_no_pages_message(granted))

    accounts_list = [_account(p) for p in pages]
    if page_id:
        if not any(a["fb_page_id"] == page_id for a in accounts_list):
            sys.exit(f"Error: Page {page_id} is not among the Pages you manage.")
        accounts_list.sort(key=lambda a: a["fb_page_id"] != page_id)
    default = accounts_list[0]
    data = {
        "accounts": accounts_list,
        "access_token": default["access_token"], "fb_page_id": default["fb_page_id"],
        "page_name": default["page_name"], "ig_user_id": default["ig_user_id"],
        "user_access_token": user_token, "token_obtained_at": int(time.time()),
        "user_token_expires_in": expires_in, "granted_permissions": sorted(granted),
    }
    path = credentials.save_credentials(data)
    print(f"\nLogin successful — connected {len(accounts_list)} Page(s). Saved to:\n  {path}\n")
    for i, a in enumerate(accounts_list):
        tag = "  (default)" if i == 0 else ""
        print(f"  - {a['page_name']} ({a['fb_page_id']}) | IG: {a['ig_user_id'] or 'no IG linked'}{tag}")
    print("\nTools default to the first Page; pass page_id / ig_user_id to target any other.")


def build_parser():
    p = argparse.ArgumentParser(prog="server.py login", description="Log in with Facebook; connect all Pages + Instagram accounts.")
    p.add_argument("--app-id")
    p.add_argument("--app-secret")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--page-id", help="Make this Page the default (still connects all).")
    p.add_argument("--with-publishing", action="store_true", help="Also request posting/moderation permissions (needs Meta App Review).")
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    run_login(app_id=a.app_id, app_secret=a.app_secret, port=a.port, page_id=a.page_id, with_publishing=a.with_publishing)


if __name__ == "__main__":
    main()
