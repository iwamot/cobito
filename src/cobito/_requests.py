"""Opening the answer to a request that reached the bot from outside Slack."""

from __future__ import annotations

from slack_sdk.web.async_client import AsyncWebClient

from cobito._requests_logic import QueuedRequest, opening_text


async def post_opening(client: AsyncWebClient, request: QueuedRequest) -> str:
    """
    Post the opening of the answer, and tell which thread the reply goes in.

    The opening goes at the top of the channel, starting a thread of the
    bot's own, or into the thread the request names. Slack takes about
    12,000 characters in one post, so a longer text with no title fails
    here (`msg_too_long`); a title keeps it short.

    Args:
        client (AsyncWebClient): The Slack Web API client.
        request (QueuedRequest): The request being answered.

    Returns:
        str: The timestamp of the thread to stream the reply into.
    """
    response = await client.chat_postMessage(
        channel=request.channel,
        markdown_text=opening_text(request),
        thread_ts=request.thread_ts,
    )
    return request.thread_ts or response["ts"]
