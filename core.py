#!/usr/bin/env python3
"""
Shared core for meta-social-mcp: the FastMCP instance plus shared helpers
(token/id resolution, HTTP wrappers with caching, date presets, formatting).

Env knobs:
    META_GRAPH_VERSION      Graph API version (default v19.0)
    META_CACHE_TTL          Seconds to cache GET responses (default 0 = off)
    META_ENABLE_PUBLISHING  1/true to register the write/publish tools
    META_PAGE_ACCESS_TOKEN  Global token override (single-account mode)
    FB_PAGE_ID / IG_USER_ID Default targets
"""

import datetime as _dt
import json
import os
import time
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import httpx
from mcp.server.fastmcp import FastMCP

import credentials

GRAPH_VERSION = (os.environ.get("META_GRAPH_VERSION", "").strip() or "v19.0")
GRAPH_API_BASE_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"
DEFAULT_TIMEOUT = 30.0
DEFAULT_LIMIT = 25
MAX_LIMIT = 100

TOKEN_ENV = "META_PAGE_ACCESS_TOKEN"
FB_PAGE_ID_ENV = "FB_PAGE_ID"
IG_USER_ID_ENV = "IG_USER_ID"

try:
    CACHE_TTL = float(os.environ.get("META_CACHE_TTL", "0") or 0)
except ValueError:
    CACHE_TTL = 0.0

PUBLISHING_ENABLED = os.environ.get("META_ENABLE_PUBLISHING", "").strip().lower() in ("1", "true", "yes", "on")

mcp = FastMCP("instagram_mcp")


class ResponseFormat(str, Enum):
    MARKDOWN = "markdown"
    JSON = "json"


class MetricPeriod(str, Enum):
    DAY = "day"
    WEEK = "week"
    DAYS_28 = "days_28"
    LIFETIME = "lifetime"


class DatePreset(str, Enum):
    NONE = "none"
    TODAY = "today"
    YESTERDAY = "yesterday"
    LAST_7D = "last_7d"
    LAST_14D = "last_14d"
    LAST_28D = "last_28d"
    LAST_30D = "last_30d"
    LAST_90D = "last_90d"
    THIS_MONTH = "this_month"
    PREV_MONTH = "prev_month"


class ConfigError(Exception):
    pass


def resolve_date_range(since, until, preset):
    if not preset or preset == DatePreset.NONE:
        return since, until
    today = _dt.date.today()
    day = _dt.timedelta(days=1)
    if preset == DatePreset.TODAY:
        s = e = today
    elif preset == DatePreset.YESTERDAY:
        s = e = today - day
    elif preset == DatePreset.LAST_7D:
        e, s = today, today - 7 * day
    elif preset == DatePreset.LAST_14D:
        e, s = today, today - 14 * day
    elif preset == DatePreset.LAST_28D:
        e, s = today, today - 28 * day
    elif preset == DatePreset.LAST_30D:
        e, s = today, today - 30 * day
    elif preset == DatePreset.LAST_90D:
        e, s = today, today - 90 * day
    elif preset == DatePreset.THIS_MONTH:
        s, e = today.replace(day=1), today
    elif preset == DatePreset.PREV_MONTH:
        first_this = today.replace(day=1)
        e = first_this - day
        s = e.replace(day=1)
    else:
        return since, until
    return s.isoformat(), e.isoformat()


def connected_pages_summary() -> str:
    accs = credentials.accounts()
    if not accs:
        return "(none connected — run `python server.py login`)"
    return "; ".join(f"{a.get('page_name')} ({a.get('fb_page_id')})" for a in accs)


def connected_ig_summary() -> str:
    accs = credentials.accounts()
    igs = [f"{a.get('page_name')}={a.get('ig_user_id')}" for a in accs if a.get("ig_user_id")]
    return "; ".join(igs) if igs else "(no linked Instagram accounts)"


def _account_token(account: Dict[str, Any]) -> str:
    token = account.get("access_token")
    if not token:
        raise ConfigError("The stored account has no access token. Re-run `python server.py login`.")
    return str(token)


def resolve_token(page_id=None, ig_user_id=None, post_id=None) -> str:
    env_token = os.environ.get(TOKEN_ENV, "").strip()
    if env_token:
        return env_token
    accs = credentials.accounts()
    if not accs:
        raise ConfigError(
            "Missing access token. Run `python server.py login` to connect account(s), "
            f"or set the {TOKEN_ENV} environment variable."
        )
    if page_id:
        match = next((a for a in accs if str(a.get("fb_page_id")) == str(page_id)), None)
        if not match:
            raise ConfigError(f"Page {page_id} is not connected. Connected pages: {connected_pages_summary()}.")
        return _account_token(match)
    if post_id:
        prefix = str(post_id).split("_", 1)[0] if "_" in str(post_id) else None
        if prefix:
            match = next((a for a in accs if str(a.get("fb_page_id")) == prefix), None)
            if match:
                return _account_token(match)
        if len(accs) == 1:
            return _account_token(accs[0])
        raise ConfigError(
            f"Could not determine which connected Page owns post {post_id}. Pass page_id. "
            f"Connected pages: {connected_pages_summary()}."
        )
    if ig_user_id:
        match = next((a for a in accs if a.get("ig_user_id") and str(a["ig_user_id"]) == str(ig_user_id)), None)
        if not match:
            raise ConfigError(f"Instagram account {ig_user_id} is not connected. Linked: {connected_ig_summary()}.")
        return _account_token(match)
    return _account_token(accs[0])


def resolve_id(explicit, env_var, store_key, label) -> str:
    if explicit and explicit.strip():
        return explicit.strip()
    value = credentials.resolve(env_var, store_key)
    if value:
        return value
    raise ConfigError(
        f"No {label} provided. Pass it explicitly, run `python server.py login`, "
        f"or set the {env_var} environment variable."
    )


_cache: Dict[Any, Tuple[float, Dict[str, Any]]] = {}


async def graph_get(path: str, params: Dict[str, Any], token: str, cache: bool = True) -> Dict[str, Any]:
    request_params = {k: v for k, v in params.items() if v is not None}
    request_params["access_token"] = token
    key = None
    if cache and CACHE_TTL > 0:
        key = (path, tuple(sorted((k, str(v)) for k, v in request_params.items() if k != "access_token")), token[:12])
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    url = f"{GRAPH_API_BASE_URL}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
        response = await client.get(url, params=request_params)
        response.raise_for_status()
        data = response.json()
    if key is not None:
        _cache[key] = (time.time() + CACHE_TTL, data)
    return data


async def graph_post(path: str, data: Dict[str, Any], token: str) -> Dict[str, Any]:
    payload = {k: v for k, v in data.items() if v is not None}
    payload["access_token"] = token
    url = f"{GRAPH_API_BASE_URL}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
        response = await client.post(url, data=payload)
        response.raise_for_status()
        return response.json()


async def graph_delete(path: str, token: str) -> Dict[str, Any]:
    url = f"{GRAPH_API_BASE_URL}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
        response = await client.delete(url, params={"access_token": token})
        response.raise_for_status()
        return response.json()


def _format_graph_error(e: httpx.HTTPStatusError) -> str:
    status = e.response.status_code
    err: Dict[str, Any] = {}
    try:
        err = e.response.json().get("error", {})
    except Exception:  # noqa: BLE001
        err = {}
    message = err.get("message", "")
    code = err.get("code")
    subcode = err.get("error_subcode")
    if code == 190 or status == 401:
        return (f"Error: Access token is invalid or expired (code 190). Run "
                f"`python server.py login` to reconnect. Graph API said: {message or 'OAuthException'}")
    if code in (102, 463, 467):
        return f"Error: Session/token problem — re-run `python server.py login`. Graph API said: {message}"
    if code in (10, 200, 803) or status == 403:
        return ("Error: Permission denied. The token lacks a required permission (publishing "
                "needs pages_manage_posts / instagram_content_publish / instagram_manage_comments "
                "via `login --with-publishing` + Meta App Review) or the user lacks a role. "
                f"Graph API said: {message}")
    if code == 100:
        return ("Error: Invalid parameter or unsupported field/metric (code 100"
                + (f", subcode {subcode}" if subcode else "")
                + f"). Some metrics are deprecated in newer Graph versions. Graph API said: {message}")
    if code in (4, 17, 32) or status == 429:
        return f"Error: Rate limit / quota exceeded. Wait before retrying. Graph API said: {message}"
    if status == 404:
        return f"Error: Object not found. Check the ID and token access. Graph API said: {message}"
    return f"Error: Graph API request failed (HTTP {status}, code {code}). {message}".strip()


def handle_error(e: Exception) -> str:
    if isinstance(e, ConfigError):
        return f"Error: {e}"
    if isinstance(e, httpx.HTTPStatusError):
        return _format_graph_error(e)
    if isinstance(e, httpx.TimeoutException):
        return "Error: Request to the Graph API timed out. Please try again."
    if isinstance(e, httpx.RequestError):
        return f"Error: Network error contacting the Graph API: {e}"
    return f"Error: Unexpected {type(e).__name__}: {e}"


def paging_meta(data: Dict[str, Any]) -> Dict[str, Optional[str]]:
    paging = data.get("paging", {}) or {}
    cursors = paging.get("cursors", {}) or {}
    return {"next": paging.get("next"), "after_cursor": cursors.get("after")}


def wrap_list_response(items: List[Dict[str, Any]], data: Dict[str, Any]) -> Dict[str, Any]:
    meta = paging_meta(data)
    return {
        "count": len(items),
        "items": items,
        "has_more": bool(meta["next"]),
        "next_cursor": meta["after_cursor"],
        "next_page_url": meta["next"],
    }


def insights_to_dict(insights_data: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for entry in insights_data.get("data", []):
        name = entry.get("name")
        values = entry.get("values", [])
        if not name:
            continue
        if len(values) == 1:
            result[name] = values[0].get("value")
        else:
            result[name] = [{"value": v.get("value"), "end_time": v.get("end_time")} for v in values]
    return result


def sum_insight_series(insights_data: Dict[str, Any]) -> Dict[str, Any]:
    """Sum each metric's daily values into a single total (for date-range insights)."""
    totals: Dict[str, Any] = {}
    for entry in insights_data.get("data", []):
        name = entry.get("name")
        if not name:
            continue
        total = 0
        numeric = True
        for v in entry.get("values", []):
            val = v.get("value")
            if isinstance(val, (int, float)):
                total += val
            else:
                numeric = False
                break
        totals[name] = total if numeric else insights_to_dict({"data": [entry]}).get(name)
    return totals


def emit(payload: Any, fmt: "ResponseFormat", title: str) -> str:
    if fmt == ResponseFormat.JSON:
        return json.dumps(payload, indent=2, ensure_ascii=False)
    lines = [f"# {title}", ""]
    _render_md(payload, lines, 0)
    return "\n".join(lines)


def _render_md(value: Any, lines: List[str], level: int) -> None:
    indent = "  " * level
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, (dict, list)):
                lines.append(f"{indent}- **{k}**:")
                _render_md(v, lines, level + 1)
            else:
                lines.append(f"{indent}- **{k}**: {v}")
    elif isinstance(value, list):
        if not value:
            lines.append(f"{indent}- _(none)_")
        for i, item in enumerate(value):
            if isinstance(item, dict):
                lines.append(f"{indent}- Item {i + 1}:")
                _render_md(item, lines, level + 1)
            else:
                lines.append(f"{indent}- {item}")
    else:
        lines.append(f"{indent}{value}")
