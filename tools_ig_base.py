#!/usr/bin/env python3
"""Instagram base read-only tools: profile, carousel children, follower growth,
engagement rate, content-type performance, best time to post, accounts listing,
metric catalogue, all-accounts summary, and resources."""

import asyncio
import datetime as _dt
from collections import defaultdict
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field

import core
import credentials
from core import (
    IG_USER_ID_ENV, GRAPH_VERSION, ResponseFormat,
    mcp, graph_get, resolve_id, resolve_token, handle_error,
    insights_to_dict, emit,
)

_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}
_LOCAL = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}


def _ig_token(ig_id: Optional[str]):
    hint = ig_id or credentials.default_ig_user_id()
    return resolve_token(ig_user_id=hint) if hint else resolve_token()


def _parse_ts(ts: str):
    if not ts:
        return None
    try:
        return _dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        try:
            return _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None


class ListAccountsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgUserInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgChildrenInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="Carousel media ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgGrowthInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    days: int = Field(default=30, ge=2, le=90, description="Days of history.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgScanInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    scan: int = Field(default=20, ge=1, le=100, description="Recent media to analyze.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class MetricsCatalogueInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    response_format: ResponseFormat = Field(default=ResponseFormat.JSON, description="markdown or json.")


@mcp.tool(name="list_connected_accounts", annotations={"title": "List Connected Accounts", **_LOCAL})
async def list_connected_accounts(params: ListAccountsInput) -> str:
    """List all connected Instagram accounts (offline; no token). First is the default."""
    try:
        accs = [a for a in credentials.accounts() if a.get("ig_user_id")]
        items = [{"page_name": a.get("page_name"), "ig_user_id": a.get("ig_user_id"), "fb_page_id": a.get("fb_page_id")} for a in accs]
        payload = {"count": len(items), "default_ig_user_id": items[0]["ig_user_id"] if items else None, "accounts": items}
        if not items:
            payload["note"] = "No Instagram accounts connected. Run `python server.py login` (the Page must have a linked IG Business account)."
        return emit(payload, params.response_format, "Connected Instagram Accounts")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_profile", annotations={"title": "Get Instagram Profile", **_RO})
async def ig_get_profile(params: IgUserInput) -> str:
    """IG profile: username, name, biography, website, followers_count, follows_count, media_count, profile picture."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(ig_user_id, {"fields": "id,username,name,biography,website,followers_count,follows_count,media_count,profile_picture_url"}, token)
        return emit(data, params.response_format, f"Instagram Profile ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_children", annotations={"title": "Get Instagram Carousel Children", **_RO})
async def ig_get_media_children(params: IgChildrenInput) -> str:
    """List the individual images/videos inside an Instagram carousel post."""
    try:
        media_id = params.media_id
        token = _ig_token(params.ig_user_id)
        data = await graph_get(f"{media_id}/children", {"fields": "id,media_type,media_url,permalink,timestamp"}, token)
        items = data.get("data", [])
        return emit({"media_id": media_id, "count": len(items), "children": items}, params.response_format, f"Carousel Children ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_follower_growth", annotations={"title": "Instagram Follower Growth", **_RO})
async def ig_get_follower_growth(params: IgGrowthInput) -> str:
    """Daily Instagram follower_count series over N days, with net new followers."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        today = _dt.date.today()
        since = (today - _dt.timedelta(days=params.days)).isoformat()
        data = await graph_get(f"{ig_user_id}/insights", {"metric": "follower_count", "period": "day", "since": since, "until": today.isoformat()}, token)
        series = []
        for e in data.get("data", []):
            if e.get("name") == "follower_count":
                series = [{"end_time": v.get("end_time"), "value": v.get("value")} for v in e.get("values", [])]
        gained = sum(v["value"] for v in series if isinstance(v.get("value"), (int, float)))
        return emit({"ig_user_id": ig_user_id, "days": params.days, "net_new_followers": gained, "daily_series": series},
                    params.response_format, f"Instagram Follower Growth ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_engagement_rate", annotations={"title": "Instagram Engagement Rate", **_RO})
async def ig_get_engagement_rate(params: IgScanInput) -> str:
    """Average engagement rate over recent IG posts: (likes + comments + saves) / reach, and vs followers."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        prof = await graph_get(ig_user_id, {"fields": "followers_count"}, token)
        followers = prof.get("followers_count")
        listing = await graph_get(f"{ig_user_id}/media", {"fields": "id", "limit": params.scan}, token)
        media = listing.get("data", [])
        sem = asyncio.Semaphore(5)

        async def one(m):
            async with sem:
                try:
                    flat = insights_to_dict(await graph_get(f"{m['id']}/insights", {"metric": "reach,likes,comments,saved"}, token))
                    reach = flat.get("reach") or 0
                    eng = sum(flat.get(k) or 0 for k in ("likes", "comments", "saved"))
                    return (eng, reach)
                except httpx.HTTPStatusError:
                    return None
        rows = [r for r in await asyncio.gather(*[one(m) for m in media]) if r]
        if not rows:
            return "No media with insights found to compute engagement rate."
        per_post = [(e / r) for e, r in rows if r]
        avg_by_reach = round(sum(per_post) / len(per_post) * 100, 2) if per_post else None
        total_eng = sum(e for e, _ in rows)
        avg_by_followers = round((total_eng / len(rows)) / followers * 100, 2) if followers else None
        return emit({"ig_user_id": ig_user_id, "posts_analyzed": len(rows), "followers": followers,
                     "avg_engagement_rate_by_reach_pct": avg_by_reach, "avg_engagement_rate_by_followers_pct": avg_by_followers},
                    params.response_format, f"Instagram Engagement Rate ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_content_type_performance", annotations={"title": "Instagram Content-Type Performance", **_RO})
async def ig_get_content_type_performance(params: IgScanInput) -> str:
    """Group recent IG media by type (image / video / carousel / Reel) and show average reach and engagement."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        listing = await graph_get(f"{ig_user_id}/media", {"fields": "id,media_type,media_product_type", "limit": params.scan}, token)
        media = listing.get("data", [])
        sem = asyncio.Semaphore(5)

        async def one(m):
            async with sem:
                kind = "REEL" if m.get("media_product_type") == "REELS" else (m.get("media_type") or "UNKNOWN")
                try:
                    flat = insights_to_dict(await graph_get(f"{m['id']}/insights", {"metric": "reach,likes,comments,saved"}, token))
                    reach = flat.get("reach") or 0
                    eng = sum(flat.get(k) or 0 for k in ("likes", "comments", "saved"))
                    return (kind, reach, eng)
                except httpx.HTTPStatusError:
                    return (kind, None, None)
        rows = await asyncio.gather(*[one(m) for m in media])
        groups: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "reach_sum": 0, "eng_sum": 0})
        for kind, reach, eng in rows:
            g = groups[kind]
            g["count"] += 1
            if isinstance(reach, (int, float)):
                g["reach_sum"] += reach
            if isinstance(eng, (int, float)):
                g["eng_sum"] += eng
        summary = {k: {"count": g["count"], "avg_reach": round(g["reach_sum"] / g["count"], 1) if g["count"] else None,
                       "avg_engagement": round(g["eng_sum"] / g["count"], 1) if g["count"] else None}
                   for k, g in groups.items()}
        return emit({"ig_user_id": ig_user_id, "analyzed": len(rows), "by_type": summary}, params.response_format, f"Content-Type Performance ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_best_time_to_post", annotations={"title": "Instagram Best Time to Post", **_RO})
async def ig_get_best_time_to_post(params: IgScanInput) -> str:
    """Analyze recent posts' timestamps vs engagement to suggest the best weekdays and hours (UTC) to post."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        listing = await graph_get(f"{ig_user_id}/media", {"fields": "id,timestamp,like_count,comments_count", "limit": params.scan}, token)
        media = listing.get("data", [])
        days = defaultdict(lambda: {"count": 0, "eng": 0})
        hours = defaultdict(lambda: {"count": 0, "eng": 0})
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        for m in media:
            dtv = _parse_ts(m.get("timestamp"))
            if not dtv:
                continue
            eng = (m.get("like_count") or 0) + (m.get("comments_count") or 0)
            days[dtv.weekday()]["count"] += 1; days[dtv.weekday()]["eng"] += eng
            hours[dtv.hour]["count"] += 1; hours[dtv.hour]["eng"] += eng
        by_day = {names[k]: round(v["eng"] / v["count"], 1) for k, v in sorted(days.items()) if v["count"]}
        by_hour = {f"{k:02d}:00": round(v["eng"] / v["count"], 1) for k, v in sorted(hours.items()) if v["count"]}
        return emit({"ig_user_id": ig_user_id, "analyzed": len(media),
                     "best_day": max(by_day, key=by_day.get) if by_day else None,
                     "best_hour_utc": max(by_hour, key=by_hour.get) if by_hour else None,
                     "avg_engagement_by_weekday": by_day, "avg_engagement_by_hour_utc": by_hour},
                    params.response_format, f"Best Time to Post ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_all_accounts_summary", annotations={"title": "All Instagram Accounts Snapshot", **_RO})
async def ig_get_all_accounts_summary(params: ListAccountsInput) -> str:
    """Follower snapshot across every connected Instagram account."""
    try:
        accs = [a for a in credentials.accounts() if a.get("ig_user_id")]
        if not accs:
            return "Error: no Instagram accounts connected. Run `python server.py login`."

        async def snap(a):
            row = {"page_name": a.get("page_name"), "ig_user_id": a.get("ig_user_id")}
            try:
                prof = await graph_get(a["ig_user_id"], {"fields": "followers_count,media_count"}, a["access_token"])
                row["followers"] = prof.get("followers_count")
                row["media_count"] = prof.get("media_count")
            except httpx.HTTPStatusError:
                row["followers"] = None
            return row
        rows = await asyncio.gather(*[snap(a) for a in accs])
        return emit({"count": len(rows), "accounts": rows}, params.response_format, "All Instagram Accounts Snapshot")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="list_available_metrics", annotations={"title": "List Available Metrics", **_LOCAL})
async def list_available_metrics(params: MetricsCatalogueInput) -> str:
    """Instagram metric names this server requests by default for the current Graph version."""
    try:
        catalogue = {
            "graph_version": GRAPH_VERSION,
            "account_insights": ["reach", "impressions", "profile_views", "follower_count"],
            "media_image": ["impressions", "reach", "likes", "comments", "saved", "shares"],
            "media_reel": ["reach", "likes", "comments", "saved", "shares", "plays"],
            "audience": ["audience_country", "audience_city", "audience_gender_age"],
            "demographics_new": ["follower_demographics", "engaged_audience_demographics"],
            "story": ["reach", "impressions", "replies", "exits", "taps_forward", "taps_back"],
            "note": "Meta deprecates metrics across versions; if a code-100 error names a metric, drop it or set META_GRAPH_VERSION.",
        }
        return emit(catalogue, params.response_format, "Available Metrics")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.resource("instagram://accounts")
def accounts_resource() -> str:
    import json
    accs = [{"page_name": a.get("page_name"), "ig_user_id": a.get("ig_user_id")} for a in credentials.accounts() if a.get("ig_user_id")]
    return json.dumps({"count": len(accs), "accounts": accs}, indent=2)
