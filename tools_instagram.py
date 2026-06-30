#!/usr/bin/env python3
"""Instagram tools: media, media insights, account insights, audience, comments,
stories, top media, and period-over-period comparison."""

import asyncio
import datetime as _dt
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

import core
import credentials
from core import (
    DEFAULT_LIMIT, MAX_LIMIT, IG_USER_ID_ENV, ResponseFormat, MetricPeriod, DatePreset,
    mcp, graph_get, resolve_id, resolve_token, resolve_date_range, handle_error,
    insights_to_dict, sum_insight_series, wrap_list_response, emit,
)

DEFAULT_IG_ACCOUNT_METRICS = ["reach", "impressions", "profile_views", "follower_count"]
DEFAULT_IG_IMAGE_METRICS = ["impressions", "reach", "likes", "comments", "saved", "shares"]
DEFAULT_IG_REEL_METRICS = ["reach", "likes", "comments", "saved", "shares", "plays"]
DEFAULT_IG_VIDEO_METRICS = ["impressions", "reach", "likes", "comments", "saved", "shares", "plays"]
DEFAULT_IG_AUDIENCE_METRICS = ["audience_country", "audience_city", "audience_gender_age"]
_IG_KNOWN = {"impressions", "reach", "likes", "comments", "saved", "shares", "plays"}
_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}


class IgMediaInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account / IG_USER_ID.")
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max media items (1-100).")
    after: Optional[str] = Field(default=None, description="Pagination cursor.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgMediaInsightsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="IG media ID from ig_get_media.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    metrics: Optional[List[str]] = Field(default=None, max_length=25, description="Override the auto-selected metrics.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")

    @field_validator("media_id")
    @classmethod
    def _v(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("media_id cannot be empty")
        return v.strip()


class IgAccountInsightsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    metrics: Optional[List[str]] = Field(default=None, max_length=25, description="Metric names (defaults to a standard set).")
    period: MetricPeriod = Field(default=MetricPeriod.DAY, description="day, week, or days_28.")
    date_preset: DatePreset = Field(default=DatePreset.NONE, description="Convenience range; overrides since/until.")
    since: Optional[str] = Field(default=None, description="Range start (YYYY-MM-DD or UNIX).")
    until: Optional[str] = Field(default=None, description="Range end (YYYY-MM-DD or UNIX).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgAudienceInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    metrics: Optional[List[str]] = Field(default=None, max_length=10, description="Audience metrics (default: country, city, gender_age).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgMediaCommentsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="IG media ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    limit: int = Field(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="Max comments (1-100).")
    after: Optional[str] = Field(default=None, description="Pagination cursor.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgStoriesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgTopMediaInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    scan: int = Field(default=25, ge=1, le=100, description="How many recent media to fetch and score.")
    top: int = Field(default=5, ge=1, le=50, description="How many top media to return.")
    rank_by: str = Field(default="reach", description="Insight metric to rank by (reach, likes, comments, saved, plays).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgCompareInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    metrics: Optional[List[str]] = Field(default=None, max_length=25, description="Metrics to compare (default reach/impressions/profile_views).")
    days: int = Field(default=7, ge=1, le=90, description="Length in days of each period.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


def _media_token(params_ig: Optional[str]):
    ig_hint = params_ig or credentials.default_ig_user_id()
    return resolve_token(ig_user_id=ig_hint) if ig_hint else resolve_token()


@mcp.tool(name="ig_get_media", annotations={"title": "Get Instagram Media", **_RO})
async def ig_get_media(params: IgMediaInput) -> str:
    """List recent IG media: id, caption, media_type, timestamp, permalink. Cursor paginated."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/media",
                               {"fields": "id,caption,media_type,timestamp,permalink", "limit": params.limit, "after": params.after}, token)
        items = [{"id": m.get("id"), "caption": m.get("caption"), "media_type": m.get("media_type"),
                  "timestamp": m.get("timestamp"), "permalink": m.get("permalink")} for m in data.get("data", [])]
        return emit({"ig_user_id": ig_user_id, **wrap_list_response(items, data)}, params.response_format, f"Instagram Media ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_insights", annotations={"title": "Get Instagram Media Insights", **_RO})
async def ig_get_media_insights(params: IgMediaInsightsInput) -> str:
    """Per-post IG insights: impressions, reach, likes, comments, saves, shares, plays (Reels). Auto-selects by media type."""
    try:
        media_id = params.media_id
        token = _media_token(params.ig_user_id)
        media_type = None
        if params.metrics:
            metrics = params.metrics
        else:
            product_type = None
            try:
                meta = await graph_get(media_id, {"fields": "media_type,media_product_type"}, token)
                media_type, product_type = meta.get("media_type"), meta.get("media_product_type")
            except httpx.HTTPStatusError:
                pass
            metrics = DEFAULT_IG_REEL_METRICS if product_type == "REELS" else (DEFAULT_IG_VIDEO_METRICS if media_type == "VIDEO" else DEFAULT_IG_IMAGE_METRICS)
        flat = insights_to_dict(await graph_get(f"{media_id}/insights", {"metric": ",".join(metrics)}, token))
        insights = {"impressions": flat.get("impressions"), "reach": flat.get("reach"), "likes": flat.get("likes"),
                    "comments": flat.get("comments"), "saves": flat.get("saved"), "shares": flat.get("shares"), "plays": flat.get("plays")}
        for k, v in flat.items():
            if k not in _IG_KNOWN:
                insights[k] = v
        return emit({"media_id": media_id, "media_type": media_type, "insights": insights}, params.response_format, f"Instagram Media Insights ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_account_insights", annotations={"title": "Get Instagram Account Insights", **_RO})
async def ig_get_account_insights(params: IgAccountInsightsInput) -> str:
    """Account metrics by date range: reach, impressions, profile_views, follower_count. Supports date_preset."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        since, until = resolve_date_range(params.since, params.until, params.date_preset)
        metrics = params.metrics or DEFAULT_IG_ACCOUNT_METRICS
        data = await graph_get(f"{ig_user_id}/insights",
                               {"metric": ",".join(metrics), "period": params.period.value, "since": since, "until": until}, token)
        return emit({"ig_user_id": ig_user_id, "period": params.period.value, "since": since, "until": until, "metrics": insights_to_dict(data)},
                    params.response_format, f"Instagram Account Insights ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_audience", annotations={"title": "Get Instagram Audience", **_RO})
async def ig_get_audience(params: IgAudienceInput) -> str:
    """Follower demographics for an IG account: by country, city, and gender/age (lifetime). Note: newer Graph
    versions may require follower_demographics with a breakdown param — pass `metrics` to override if needed."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        metrics = params.metrics or DEFAULT_IG_AUDIENCE_METRICS
        data = await graph_get(f"{ig_user_id}/insights", {"metric": ",".join(metrics), "period": "lifetime"}, token)
        return emit({"ig_user_id": ig_user_id, "audience": insights_to_dict(data)}, params.response_format, f"Instagram Audience ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_comments", annotations={"title": "Get Instagram Media Comments", **_RO})
async def ig_get_media_comments(params: IgMediaCommentsInput) -> str:
    """List comments on an IG media item: id, text, username, timestamp, like_count, reply_count. Cursor paginated."""
    try:
        media_id = params.media_id
        token = _media_token(params.ig_user_id)
        data = await graph_get(f"{media_id}/comments",
                               {"fields": "id,text,username,timestamp,like_count,replies.summary(true)", "limit": params.limit, "after": params.after}, token)
        items = [{"id": c.get("id"), "text": c.get("text"), "username": c.get("username"), "timestamp": c.get("timestamp"),
                  "like_count": c.get("like_count"), "reply_count": ((c.get("replies") or {}).get("summary") or {}).get("total_count")}
                 for c in data.get("data", [])]
        return emit({"media_id": media_id, **wrap_list_response(items, data)}, params.response_format, f"Instagram Media Comments ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_stories", annotations={"title": "Get Instagram Stories", **_RO})
async def ig_get_stories(params: IgStoriesInput) -> str:
    """List the account's currently-active Stories (expire after 24h): id, media_type, timestamp, permalink."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/stories", {"fields": "id,media_type,timestamp,permalink"}, token)
        items = [{"id": m.get("id"), "media_type": m.get("media_type"), "timestamp": m.get("timestamp"), "permalink": m.get("permalink")}
                 for m in data.get("data", [])]
        return emit({"ig_user_id": ig_user_id, "count": len(items), "stories": items}, params.response_format, f"Instagram Stories ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_top_media", annotations={"title": "Get Top Instagram Media", **_RO})
async def ig_get_top_media(params: IgTopMediaInput) -> str:
    """Fetch recent IG media, pull insights for each, and return the top N ranked by a chosen metric (default reach)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        listing = await graph_get(f"{ig_user_id}/media", {"fields": "id,caption,media_type,permalink,timestamp", "limit": params.scan}, token)
        media = listing.get("data", [])
        metric = params.rank_by
        sem = asyncio.Semaphore(5)

        async def score(m):
            async with sem:
                try:
                    flat = insights_to_dict(await graph_get(f"{m['id']}/insights", {"metric": metric}, token))
                    val = flat.get(metric)
                    return val if isinstance(val, (int, float)) else 0
                except httpx.HTTPStatusError:
                    return 0

        scores = await asyncio.gather(*[score(m) for m in media])
        ranked = sorted(zip(media, scores), key=lambda t: t[1], reverse=True)[: params.top]
        items = [{"id": m.get("id"), "caption": (m.get("caption") or "")[:140], "media_type": m.get("media_type"),
                  "permalink": m.get("permalink"), metric: s} for m, s in ranked]
        return emit({"ig_user_id": ig_user_id, "ranked_by": metric, "scanned": len(media), "top": items},
                    params.response_format, f"Top Instagram Media ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_compare_account_insights", annotations={"title": "Compare Instagram Periods", **_RO})
async def ig_compare_account_insights(params: IgCompareInput) -> str:
    """Compare IG account metrics for the last N days vs the preceding N days, with absolute and percent change."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        metrics = params.metrics or ["reach", "impressions", "profile_views"]
        today = _dt.date.today()
        d = params.days
        cs, cu = (today - _dt.timedelta(days=d)).isoformat(), today.isoformat()
        ps, pu = (today - _dt.timedelta(days=2 * d)).isoformat(), (today - _dt.timedelta(days=d)).isoformat()
        cur = sum_insight_series(await graph_get(f"{ig_user_id}/insights", {"metric": ",".join(metrics), "period": "day", "since": cs, "until": cu}, token))
        prev = sum_insight_series(await graph_get(f"{ig_user_id}/insights", {"metric": ",".join(metrics), "period": "day", "since": ps, "until": pu}, token))
        comparison = {}
        for m in metrics:
            c, p = cur.get(m), prev.get(m)
            change = pct = None
            if isinstance(c, (int, float)) and isinstance(p, (int, float)):
                change = c - p
                pct = round((change / p) * 100, 1) if p else None
            comparison[m] = {"current": c, "previous": p, "change": change, "pct_change": pct}
        return emit({"ig_user_id": ig_user_id, "current_period": [cs, cu], "previous_period": [ps, pu], "metrics": comparison},
                    params.response_format, f"Instagram Comparison ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)
