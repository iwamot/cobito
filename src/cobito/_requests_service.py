"""Opening the answer to a request that reached the bot from outside Slack."""

from __future__ import annotations

from slack_sdk.web.async_client import AsyncWebClient

from cobito._fields_logic import NoTimestampError
from cobito._replies_logic import OPENING_METADATA
from cobito._requests_logic import QueuedRequest, opening_text, thread_of_answer


async def post_opening(client: AsyncWebClient, request: QueuedRequest) -> str:
    """
    Post the opening of the answer, and tell which thread the reply goes in.

    The opening goes at the top of the channel, starting a thread of the
    bot's own, or into the thread the request names. It is marked as one in
    its metadata, so that later turns tell it from the bot's replies
    (`is_bot_reply`). Slack takes about 12,000 characters in one post, so a
    longer prompt with no Slack message fails here (`msg_too_long`).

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
        metadata=OPENING_METADATA,
    )
    thread_ts = thread_of_answer(request, response.data)
    if isinstance(thread_ts, NoTimestampError):
        raise thread_ts
    return thread_ts
