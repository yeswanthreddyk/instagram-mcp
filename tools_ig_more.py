#!/usr/bin/env python3
"""More Instagram read-only tools: demographics (new API), profile activity,
competitor compare, IG account overview, media-by-type, shopping/product tags,
catalogs, recently-searched hashtags, live media, and mentioned media."""

import asyncio
import datetime as _dt
from collections import defaultdict
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

import core
import credentials
from core import (
    DEFAULT_LIMIT, MAX_LIMIT, IG_USER_ID_ENV, ResponseFormat,
    mcp, graph_get, resolve_id, resolve_token, handle_error,
    insights_to_dict, sum_insight_series, wrap_list_response, emit,
)
from tools_ig_extra import _total_values

_RO = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}


def _ig_token(ig_id: Optional[str]):
    hint = ig_id or credentials.default_ig_user_id()
    return resolve_token(ig_user_id=hint) if hint else resolve_token()


def _avg_engagement(media_items: List[Dict[str, Any]]) -> Optional[float]:
    vals = [(m.get("like_count") or 0) + (m.get("comments_count") or 0) for m in media_items]
    return round(sum(vals) / len(vals), 1) if vals else None


class IgDemographicsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    kind: str = Field(default="followers", description="'followers' (all followers) or 'engaged' (recently engaged audience).")
    breakdown: str = Field(default="country", description="Breakdown dimension: country, city, age, or gender.")
    timeframe: str = Field(default="last_30_days", description="last_14_days, last_30_days, last_90_days, this_month, prev_month, this_week, prev_week.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgProfileActivityInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    days: int = Field(default=14, ge=1, le=30, description="Look-back window in days.")
    breakdown: Optional[str] = Field(default="contact_button_type", description="Optional breakdown (e.g. contact_button_type). Set empty for none.")
    metrics: Optional[List[str]] = Field(default=None, max_length=10, description="Override metrics (default profile_links_taps).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgCompetitorCompareInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    username: str = Field(..., min_length=1, description="Competitor's public Business/Creator username (without @).")
    ig_user_id: Optional[str] = Field(default=None, description="Your IG user ID. Defaults to the connected default account.")
    scan: int = Field(default=12, ge=1, le=25, description="Recent posts to average engagement over, for each account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")

    @field_validator("username")
    @classmethod
    def _v(cls, v: str) -> str:
        return v.lstrip("@").strip()


class IgOverviewInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgMediaByTypeInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    kind: str = Field(..., description="IMAGE, VIDEO, CAROUSEL_ALBUM, or REEL.")
    scan: int = Field(default=50, ge=1, le=100, description="How many recent media to scan before filtering.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")

    @field_validator("kind")
    @classmethod
    def _v(cls, v: str) -> str:
        return v.strip().upper()


class IgMediaIdInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="IG media ID.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgUserOnlyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    ig_user_id: Optional[str] = Field(default=None, description="IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgMentionedMediaInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    media_id: str = Field(..., min_length=1, description="The media ID (from a mention webhook/notification) you were @mentioned in.")
    ig_user_id: Optional[str] = Field(default=None, description="Your IG user ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


@mcp.tool(name="ig_get_demographics", annotations={"title": "Instagram Demographics", **_RO})
async def ig_get_demographics(params: IgDemographicsInput) -> str:
    """Follower or engaged-audience demographics via the newer API: distribution by country, city, age, or gender."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        metric = "engaged_audience_demographics" if params.kind.lower().startswith("eng") else "follower_demographics"
        data = await graph_get(f"{ig_user_id}/insights",
                               {"metric": metric, "metric_type": "total_value", "period": "lifetime",
                                "timeframe": params.timeframe, "breakdown": params.breakdown}, token)
        return emit({"ig_user_id": ig_user_id, "kind": metric, "breakdown": params.breakdown, "timeframe": params.timeframe,
                     "demographics": _total_values(data)}, params.response_format, f"Instagram Demographics ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_profile_activity", annotations={"title": "Instagram Profile Activity", **_RO})
async def ig_get_profile_activity(params: IgProfileActivityInput) -> str:
    """Actions people take from your profile: profile-link taps (website, call, email, directions, text) by type."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        metrics = params.metrics or ["profile_links_taps"]
        since = (_dt.date.today() - _dt.timedelta(days=params.days)).isoformat()
        q = {"metric": ",".join(metrics), "metric_type": "total_value", "period": "day", "since": since, "until": _dt.date.today().isoformat()}
        if params.breakdown:
            q["breakdown"] = params.breakdown
        data = await graph_get(f"{ig_user_id}/insights", q, token)
        return emit({"ig_user_id": ig_user_id, "since": since, "activity": _total_values(data)}, params.response_format, f"Instagram Profile Activity ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_compare_to_competitor", annotations={"title": "Compare to Competitor", **_RO})
async def ig_compare_to_competitor(params: IgCompetitorCompareInput) -> str:
    """Side-by-side: your account vs a public competitor (followers, avg engagement per recent post, engagement-by-followers %)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        mine_prof = await graph_get(ig_user_id, {"fields": "username,followers_count"}, token)
        mine_media = await graph_get(f"{ig_user_id}/media", {"fields": "like_count,comments_count", "limit": params.scan}, token)
        mine_avg = _avg_engagement(mine_media.get("data", []))
        mine_followers = mine_prof.get("followers_count")

        fields = (f"business_discovery.username({params.username})"
                  f"{{username,followers_count,media_count,media.limit({params.scan}){{like_count,comments_count}}}}")
        comp_raw = await graph_get(ig_user_id, {"fields": fields}, token)
        comp = comp_raw.get("business_discovery") or {}
        comp_media = (comp.get("media") or {}).get("data", [])
        comp_avg = _avg_engagement(comp_media)
        comp_followers = comp.get("followers_count")

        def rate(avg, foll):
            return round(avg / foll * 100, 3) if isinstance(avg, (int, float)) and foll else None

        payload = {
            "you": {"username": mine_prof.get("username"), "followers": mine_followers, "avg_engagement_per_post": mine_avg,
                    "engagement_rate_by_followers_pct": rate(mine_avg, mine_followers)},
            "competitor": {"username": comp.get("username") or params.username, "followers": comp_followers,
                           "media_count": comp.get("media_count"), "avg_engagement_per_post": comp_avg,
                           "engagement_rate_by_followers_pct": rate(comp_avg, comp_followers)},
        }
        return emit(payload, params.response_format, f"You vs @{params.username}")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_account_overview", annotations={"title": "Instagram Account Overview", **_RO})
async def ig_account_overview(params: IgOverviewInput) -> str:
    """IG-only combined snapshot: profile, 7d-vs-prior-7d reach, and top 3 recent media by reach. Sections fail independently."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        report: Dict[str, Any] = {"ig_user_id": ig_user_id}
        try:
            prof = await graph_get(ig_user_id, {"fields": "username,followers_count,follows_count,media_count"}, token)
            report["profile"] = prof
        except httpx.HTTPStatusError as e:
            report["profile"] = core._format_graph_error(e)
        try:
            today = _dt.date.today()
            cs, cu = (today - _dt.timedelta(days=7)).isoformat(), today.isoformat()
            ps, pu = (today - _dt.timedelta(days=14)).isoformat(), (today - _dt.timedelta(days=7)).isoformat()
            cur = sum_insight_series(await graph_get(f"{ig_user_id}/insights", {"metric": "reach", "period": "day", "since": cs, "until": cu}, token))
            prev = sum_insight_series(await graph_get(f"{ig_user_id}/insights", {"metric": "reach", "period": "day", "since": ps, "until": pu}, token))
            c, p = cur.get("reach"), prev.get("reach")
            report["reach_7d"] = {"current": c, "previous": p,
                                  "pct_change": round((c - p) / p * 100, 1) if isinstance(c, (int, float)) and isinstance(p, (int, float)) and p else None}
        except httpx.HTTPStatusError as e:
            report["reach_7d"] = core._format_graph_error(e)
        try:
            listing = await graph_get(f"{ig_user_id}/media", {"fields": "id,caption,permalink", "limit": 15}, token)
            media = listing.get("data", [])
            sem = asyncio.Semaphore(5)

            async def score(m):
                async with sem:
                    try:
                        flat = insights_to_dict(await graph_get(f"{m['id']}/insights", {"metric": "reach"}, token))
                        return flat.get("reach") or 0
                    except httpx.HTTPStatusError:
                        return 0
            scores = await asyncio.gather(*[score(m) for m in media])
            top = sorted(zip(media, scores), key=lambda t: t[1], reverse=True)[:3]
            report["top_media"] = [{"id": m.get("id"), "caption": (m.get("caption") or "")[:80], "reach": s, "permalink": m.get("permalink")} for m, s in top]
        except httpx.HTTPStatusError as e:
            report["top_media"] = core._format_graph_error(e)
        return emit(report, params.response_format, f"Instagram Account Overview ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_media_by_type", annotations={"title": "Instagram Media by Type", **_RO})
async def ig_get_media_by_type(params: IgMediaByTypeInput) -> str:
    """List only your recent media of a given kind: IMAGE, VIDEO, CAROUSEL_ALBUM, or REEL."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/media",
                               {"fields": "id,caption,media_type,media_product_type,permalink,timestamp", "limit": params.scan}, token)
        out = []
        for m in data.get("data", []):
            is_reel = m.get("media_product_type") == "REELS"
            kind = "REEL" if is_reel else (m.get("media_type") or "")
            if params.kind == "REEL" and not is_reel:
                continue
            if params.kind != "REEL" and m.get("media_type") != params.kind:
                continue
            out.append({"id": m.get("id"), "caption": (m.get("caption") or "")[:140], "kind": kind,
                        "permalink": m.get("permalink"), "timestamp": m.get("timestamp")})
        return emit({"ig_user_id": ig_user_id, "kind": params.kind, "count": len(out), "media": out}, params.response_format, f"Instagram {params.kind} Media ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_product_tags", annotations={"title": "Instagram Product Tags", **_RO})
async def ig_get_product_tags(params: IgMediaIdInput) -> str:
    """List shopping product tags on a media item (product_id, merchant, name) — for Instagram Shopping posts."""
    try:
        media_id = params.media_id
        token = _ig_token(params.ig_user_id)
        data = await graph_get(f"{media_id}/product_tags", {}, token)
        items = data.get("data", [])
        return emit({"media_id": media_id, "count": len(items), "product_tags": items}, params.response_format, f"Instagram Product Tags ({media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_available_catalogs", annotations={"title": "Instagram Catalogs", **_RO})
async def ig_get_available_catalogs(params: IgUserOnlyInput) -> str:
    """List product catalogs available to this Instagram account (for Shopping)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/available_catalogs", {}, token)
        items = data.get("data", [])
        return emit({"ig_user_id": ig_user_id, "count": len(items), "catalogs": items}, params.response_format, f"Instagram Catalogs ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_recently_searched_hashtags", annotations={"title": "Instagram Recently Searched Hashtags", **_RO})
async def ig_get_recently_searched_hashtags(params: IgUserOnlyInput) -> str:
    """List the hashtags this account recently searched (these count toward the ~30-per-7-days hashtag query limit)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/recently_searched_hashtags", {"fields": "id,name"}, token)
        items = data.get("data", [])
        return emit({"ig_user_id": ig_user_id, "count": len(items), "hashtags": items}, params.response_format, f"Recently Searched Hashtags ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_live_media", annotations={"title": "Instagram Live Media", **_RO})
async def ig_get_live_media(params: IgUserOnlyInput) -> str:
    """List the account's currently/recently live broadcasts (id, media_type, permalink, timestamp)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        data = await graph_get(f"{ig_user_id}/live_media", {"fields": "id,media_type,permalink,timestamp"}, token)
        items = data.get("data", [])
        return emit({"ig_user_id": ig_user_id, "count": len(items), "live_media": items}, params.response_format, f"Instagram Live Media ({ig_user_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)


@mcp.tool(name="ig_get_mentioned_media", annotations={"title": "Instagram Mentioned Media", **_RO})
async def ig_get_mentioned_media(params: IgMentionedMediaInput) -> str:
    """Read a media item your account was @mentioned in (by media ID, e.g. from a mention notification)."""
    try:
        ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
        token = resolve_token(ig_user_id=ig_user_id)
        fields = f"mentioned_media.media_id({params.media_id}){{id,caption,media_type,permalink,like_count,comments_count,username,timestamp}}"
        data = await graph_get(ig_user_id, {"fields": fields}, token)
        return emit({"ig_user_id": ig_user_id, "mentioned_media": data.get("mentioned_media")}, params.response_format, f"Instagram Mentioned Media ({params.media_id})")
    except Exception as e:  # noqa: BLE001
        return handle_error(e)
