#!/usr/bin/env python3
"""Instagram publishing & moderation (WRITE) tools. Registered only when
META_ENABLE_PUBLISHING is set. Needs instagram_content_publish /
instagram_manage_comments (Meta App Review). Call register()."""

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

import core
import credentials
from core import IG_USER_ID_ENV, ResponseFormat, mcp, graph_post, graph_delete, resolve_id, resolve_token, handle_error, emit

_W = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": True}
_DEL = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": True}


class IgPublishInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    image_url: str = Field(..., min_length=1, description="Public HTTPS URL of the image to publish.")
    caption: Optional[str] = Field(default=None, description="Optional caption.")
    ig_user_id: Optional[str] = Field(default=None, description="IG account ID. Defaults to the connected default account.")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgReplyInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    comment_id: str = Field(..., min_length=1, description="IG comment ID to reply to.")
    message: str = Field(..., min_length=1, description="Reply text.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


class IgDeleteInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    comment_id: str = Field(..., min_length=1, description="IG comment ID to delete.")
    ig_user_id: Optional[str] = Field(default=None, description="Owning IG account ID (disambiguation).")
    response_format: ResponseFormat = Field(default=ResponseFormat.MARKDOWN, description="markdown or json.")


def _ig_token(ig_id: Optional[str]):
    hint = ig_id or credentials.default_ig_user_id()
    return resolve_token(ig_user_id=hint) if hint else resolve_token()


def register() -> int:
    @mcp.tool(name="ig_publish_media", annotations={"title": "Publish Instagram Image", **_W})
    async def ig_publish_media(params: IgPublishInput) -> str:
        """Publish a single image to Instagram (two-step: create container then publish). Requires instagram_content_publish."""
        try:
            ig_user_id = resolve_id(params.ig_user_id, IG_USER_ID_ENV, "ig_user_id", "Instagram user ID")
            token = resolve_token(ig_user_id=ig_user_id)
            container = await graph_post(f"{ig_user_id}/media", {"image_url": params.image_url, "caption": params.caption}, token)
            creation_id = container.get("id")
            if not creation_id:
                return f"Error: media container was not created. Response: {container}"
            published = await graph_post(f"{ig_user_id}/media_publish", {"creation_id": creation_id}, token)
            return emit({"ig_user_id": ig_user_id, "creation_id": creation_id, "result": published}, params.response_format, "Instagram Media Published")
        except Exception as e:  # noqa: BLE001
            return handle_error(e)

    @mcp.tool(name="ig_reply_comment", annotations={"title": "Reply to Instagram Comment", **_W})
    async def ig_reply_comment(params: IgReplyInput) -> str:
        """Reply to an Instagram comment. Requires instagram_manage_comments."""
        try:
            token = _ig_token(params.ig_user_id)
            res = await graph_post(f"{params.comment_id}/replies", {"message": params.message}, token)
            return emit({"comment_id": params.comment_id, "result": res}, params.response_format, "Instagram Reply Posted")
        except Exception as e:  # noqa: BLE001
            return handle_error(e)

    @mcp.tool(name="ig_delete_comment", annotations={"title": "Delete Instagram Comment", **_DEL})
    async def ig_delete_comment(params: IgDeleteInput) -> str:
        """Delete an Instagram comment. Requires instagram_manage_comments."""
        try:
            token = _ig_token(params.ig_user_id)
            res = await graph_delete(f"{params.comment_id}", token)
            return emit({"comment_id": params.comment_id, "result": res}, params.response_format, "Instagram Comment Deleted")
        except Exception as e:  # noqa: BLE001
            return handle_error(e)

    return 3
