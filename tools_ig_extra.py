#!/usr/bin/env python3
"""Extra Instagram read-only tools: business discovery (competitor lookup),
reel insights, media details, bulk media insights, comment replies, reach
breakdown, online followers, and publishing limit."""

import asyncio
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

import core
import credentials
from core import (
    DEFAULT_LIMIT, MAX_LIMIT, IG_USER_ID_ENV, ResponseFormat,
    mcp, graph_get, resolve_id, resolve_token, handle_error,
    insights_to_dict, wrap_list_response, emit,
)

_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}

SAFE_MEDIA_METRICS = ["reach", "likes", "comments", "saved"]
DEFAULT_REEL_METRICS = ["reach", "plays", "likes", "comments", "saved", "shares",
                        "ig_reels_avg_watch_time", "ig_reels_video_view_total_time"]
DEFAULT_BREAKDOWN_METRICS = ["reach", "accounts_engaged", "total_interactions"]


def _ig_token(ig_id: Optional[str]):
    hint = ig_id or credentials.default_ig_user_id()
    return resolve_token(ig_user_id=hint) if hint else resolve_token()


def _total_values(data: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for e in data.get("data", []):
        name = e.get("name")
        tv = e.get("total_value") or {}
        if "breakdowns" in tv:
            rows = []
            for b in tv.get("breakdowns", []):
                keys = b.get("dimension_keys", [])
                for r in b.get("results", []):
                    rows.append({"dimensions": dict(zip(keys, r.get("dimension_values", []))), "value": r.get("value")})
            out[name] = {"total": tv.get("value"), "breakdowns": rows}
        else:
            out[name] = tv.get("value")
    return out


class IgBusinessDiscoveryInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    username: str = Field(..., min_length=1, description="Public Business/Creator username to look up (without @).")
    ig_user_id: Optional[str] = Field(default=None, description="Your querying IG user ID. Defaults to the connected default account.")
    media_limit: int = Field(default=10, ge=0, le=50, description="How many of the target's recent media to include (0 = none).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")

    @field_validator("username")
    @classmethod
    def _v(cls, v: str) -> str:
        return v.lstrip("@").strip()


class IgReelInsightsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="Reel media ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    metrics: Optional[List[str]] = Field(default=None, max_length=20, description="Override the reel metric set.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgMediaDetailsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="IG media ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgBulkInsightsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_ids: Optional[List[str]] = Field(default=None, max_length=50, description="Specific media IDs. If omitted, the most recent media are scanned.")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    scan: int = Field(default=15, ge=1, le=50, description="If media_ids is omitted, how many recent media to pull insights for.")
    metrics: Optional[List[str]] = Field(default=None, max_length=15, description="Metrics per media (default reach/likes/comments/saved).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgCommentRepliesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    comment_id: str = Field(..., min_length=1, description="Parent comment ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max replies (1-100).")
    after: Optional[str] = Field(default=None, description="Pagination cursor.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgReachBreakdownInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    metrics: Optional[List[str]] = Field(default=None, max_length=15, description="total_value metrics (default reach, accounts_engaged, total_interactions).")
    breakdown: Optional[str] = Field(default=None, description="Optional breakdown dimension, e.g. follow_type, media_product_type.")
    days: int = Field(default=7, ge=1, le=30, description="Look-back window in days.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgOnlineFollowersInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgPublishLimitInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


@mcp.tool(name="ig_business_discovery", annotations={"title": "Instagram Business Discovery", **_RO})
async def ig_business_discovery(params: IgBusinessDiscoveryInput) -> str:
    """Look up ANY public Instagram Business/Creator account by username: followers, follows, media count,
    bio/website, and recent media with like/comment counts. Great for competitor benchmarking."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        media_part = ""
        if params.media_limit:
            media_part = f",media.limit({params.media_limit}){{id,caption,media_type,permalink,like_count,comments_count,timestamp}}"
        fields = (f"business_discovery.username({params.username})"
                  f"{{username,name,followers_count,follows_count,media_count,biography,website,profile_picture_url{media_part}}}")
        data = await graph_get(ig_user_id, {"fields": fields}, token)
        bd = data.get("business_discovery")
        if not bd:
            return f"No public Business/Creator account found for @{params.username}."
        media = bd.pop("media", {}) if isinstance(bd.get("media"), dict) else {}
        bd["recent_media"] = media.get("data", [])
        return emit(bd, params.response_format, f"Business Discovery (@{params.username})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_reel_insights", annotations={"title": "Instagram Reel Insights", **_RO})
async def ig_get_reel_insights(params: IgReelInsightsInput) -> str:
    """Reels-specific insights: plays, reach, avg/total watch time, replays, likes, comments, saves, shares.
    If a metric is unsupported in your Graph version, the call retries with a safe subset."""
    try:
        media_id = params.media_id
        token = _ig_token(params.ig_user_id)
        metrics = params.metrics or DEFAULT_REEL_METRICS
        try:
            data = await graph_get(f"{media_id}/insights", {"metric": ",".join(metrics)}, token)
        except httpx.HTTPStatusError as e:
            code = None
            try:
                code = e.response.json().get("error", {}).get("code")
            except Exception:  # noqa: BLE001
                code = None
            if code == 100:
                data = await graph_get(f"{media_id}/insights", {"metric": ",".join(SAFE_MEDIA_METRICS + ["plays", "shares"])}, token)
            else:
                raise
        return emit({"media_id": media_id, "insights": insights_to_dict(data)}, params.response_format, f"Instagram Reel Insights ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_details", annotations={"title": "Instagram Media Details", **_RO})
async def ig_get_media_details(params: IgMediaDetailsInput) -> str:
    """Full detail for a single media item: caption, type, URLs, permalink, timestamp, like/comments counts, comments-enabled."""
    try:
        media_id = params.media_id
        token = _ig_token(params.ig_user_id)
        data = await graph_get(media_id, {"fields": "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp,like_count,comments_count,is_comment_enabled,owner,username"}, token)
        return emit(data, params.response_format, f"Instagram Media Details ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_insights_bulk", annotations={"title": "Instagram Bulk Media Insights", **_RO})
async def ig_get_media_insights_bulk(params: IgBulkInsightsInput) -> str:
    """Fetch insights for many media at once (concurrently). Provide media_ids, or omit them to scan recent media."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        ids = params.media_ids
        if not ids:
            listing = await graph_get(f"{ig_user_id}/media", {"fields": "id", "limit": params.scan}, token)
            ids = [m["id"] for m in listing.get("data", [])]
        metrics = params.metrics or SAFE_MEDIA_METRICS
        sem = asyncio.Semaphore(5)

        async def one(mid):
            async with sem:
                try:
                    flat = insights_to_dict(await graph_get(f"{mid}/insights", {"metric": ",".join(metrics)}, token))
                    return {"media_id": mid, "insights": flat}
                except httpx.HTTPStatusError as e:
                    return {"media_id": mid, "error": core._format_graph_error(e)}

        results = await asyncio.gather(*[one(i) for i in ids])
        return emit({"ig_user_id": ig_user_id, "count": len(results), "media": results}, params.response_format, f"Bulk Media Insights ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_comment_replies", annotations={"title": "Instagram Comment Replies", **_RO})
async def ig_get_comment_replies(params: IgCommentRepliesInput) -> str:
    """List the threaded replies under a specific Instagram comment: id, text, username, timestamp, like_count."""
    try:
        comment_id = params.comment_id
        token = _ig_token(params.ig_user_id)
        data = await graph_get(f"{comment_id}/replies",
                               {"fields": "id,text,username,timestamp,like_count", "limit": params.limit, "after": params.after}, token)
        items = [{"id": c.get("id"), "text": c.get("text"), "username": c.get("username"), "timestamp": c.get("timestamp"), "like_count": c.get("like_count")}
                 for c in data.get("data", [])]
        return emit({"comment_id": comment_id, **wrap_list_response(items, data)}, params.response_format, f"Instagram Comment Replies ({comment_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_reach_breakdown", annotations={"title": "Instagram Reach Breakdown", **_RO})
async def ig_get_reach_breakdown(params: IgReachBreakdownInput) -> str:
    """Newer account metrics via total_value: reach, accounts_engaged, total_interactions — optionally split by a
    breakdown dimension (e.g. follow_type = followers vs non-followers, or media_product_type)."""
    try:
        import datetime as _dt
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        metrics = params.metrics or DEFAULT_BREAKDOWN_METRICS
        today = _dt.date.today()
        since = (today - _dt.timedelta(days=params.days)).isoformat()
        q = {"metric": ",".join(metrics), "metric_type": "total_value", "period": "day", "since": since, "until": today.isoformat()}
        if params.breakdown:
            q["breakdown"] = params.breakdown
        data = await graph_get(f"{ig_user_id}/insights", q, token)
        return emit({"ig_user_id": ig_user_id, "since": since, "until": today.isoformat(), "breakdown": params.breakdown, "metrics": _total_values(data)},
                    params.response_format, f"Instagram Reach Breakdown ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_online_followers", annotations={"title": "Instagram Online Followers", **_RO})
async def ig_get_online_followers(params: IgOnlineFollowersInput) -> str:
    """When your followers are online, by hour (lifetime) — use it to refine posting times. May be unavailable on
    newer Graph versions; if so, the error explains it."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/insights", {"metric": "online_followers", "period": "lifetime"}, token)
        values = []
        for entry in data.get("data", []):
            for v in entry.get("values", []):
                values.append({"end_time": v.get("end_time"), "by_hour": v.get("value")})
        latest = values[-1]["by_hour"] if values else {}
        peak_hour = None
        if isinstance(latest, dict) and latest:
            peak_hour = max(latest.items(), key=lambda kv: kv[1])[0]
        return emit({"ig_user_id": ig_user_id, "peak_hour_utc": peak_hour, "latest_by_hour": latest, "history": values},
                    params.response_format, f"Instagram Online Followers ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_content_publishing_limit", annotations={"title": "Instagram Publishing Limit", **_RO})
async def ig_get_content_publishing_limit(params: IgPublishLimitInput) -> str:
    """How many posts remain in the rolling 24h publishing window (quota_usage and config)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/content_publishing_limit", {"fields": "config,quota_usage"}, token)
        rows = data.get("data", [])
        return emit({"ig_user_id": ig_user_id, "limit": rows[0] if rows else {}}, params.response_format, f"Instagram Publishing Limit ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)
