# cobito

[![pypi](https://img.shields.io/pypi/v/cobito.svg)](https://pypi.org/project/cobito/)
[![python](https://img.shields.io/pypi/pyversions/cobito.svg)](https://pypi.org/project/cobito/)

Turn a Slack thread into a conversation for your AI agent, and stream the agent's reply back into the thread.

cobito is the Slack side of an agent bot, kept apart from how the bot calls its model or agent. It streams a reply of any length with Slack's chat streaming, shows tool calls as tasks in the reply, marks the post being worked on, and makes a conversation smaller when the agent cannot take it.

## Install

```sh
pip install cobito
```

cobito is asynchronous and works with slack-sdk's `AsyncWebClient`, as Bolt's `AsyncApp` hands it to listeners.

## Usage

### Streaming a reply

`RotatingChatStream` has the append/stop surface of slack-sdk's `AsyncChatStream`. When a message nears Slack's length limit, the reply moves on to a new message in the same thread at a paragraph break, so no table or code block is cut in two.

```python
from cobito import RotatingChatStream, ToolUse, tool_chunks

stream = RotatingChatStream(
    client,
    channel=channel_id,
    thread_ts=thread_ts,
    recipient_team_id=team_id,
    recipient_user_id=user_id,
    buffer_size=256,
)
await stream.append(chunks=tool_chunks(started=ToolUse(name="search", tool_use_id="t1")))
await stream.append(chunks=tool_chunks(completed=ToolUse(name="search", tool_use_id="t1")))
await stream.append(markdown_text="Here is what I found.")
await stream.stop()
```

The stream opens on its first append, so a reply that fails before it has anything to show leaves no empty message behind. On shutdown, `close_open_streams(markdown_text=...)` closes every reply still streaming, with a note saying why.

### Marking the post being worked on

```python
from cobito import WaitingReaction

waiting = WaitingReaction(client, channel_id=channel_id, message_ts=message_ts)
await waiting.add()
try:
    ...  # reply
finally:
    await waiting.clear()
```

Both calls are best-effort: without the `reactions:write` scope the post goes unmarked.

### Resending a conversation that is too long

When the agent fails before sending anything back, the conversation may have been more than its model takes. Send it once more as it was, then drop the oldest turns with `drop_older_turns`, a tenth on the first try and twice as many on each try after. The newest turn is always kept, and a turn keeps a question together with the bot's replies to it.

```python
from cobito import apply_history_cut, drop_older_turns, history_cut_metadata

EVENT_TYPE = "my_bot_history"

replies = apply_history_cut(replies, bot_user_id=bot_user_id, event_type=EVENT_TYPE)
sent = replies
resent_unchanged = False
dropping_tries = 0
while True:
    cut = history_cut_metadata(sent[0]["ts"], event_type=EVENT_TYPE)
    try:
        await reply_with(sent, metadata=cut if dropping_tries else None)
        break
    except AgentFailedBeforeReplying:
        if not resent_unchanged:
            resent_unchanged = True
            continue
        dropping_tries += 1
        shorter = drop_older_turns(
            replies, bot_user_id=bot_user_id, attempt=dropping_tries
        )
        if shorter is None:
            raise
        sent = shorter
```

`history_cut_metadata` goes on the reply as message metadata (`stop(metadata=...)`), and `apply_history_cut` reads it back from the thread, so the next turn starts from what fitted. Read the thread with `conversations.replies(include_all_metadata=True)` for the metadata to be there. The event type is yours to name; a cut recorded under another type is ignored.

## API

| Name | What it does |
|---|---|
| `RotatingChatStream` | A streamed reply that continues in a new message when one fills up |
| `close_open_streams(markdown_text=)` | Close every reply still streaming, for shutdown |
| `note_after_reply(text)` | Set a note off from the reply it is appended to |
| `ToolUse`, `tool_chunks(completed=, started=, error=)` | The chunks that show a tool call starting and finishing |
| `PLAN_TITLE` | The heading over the tool calls |
| `WaitingReaction`, `WAITING_REACTION` | The reaction on the post being worked on |
| `history_cut_metadata(oldest_ts, event_type=)` | The message metadata recording where a conversation was cut |
| `apply_history_cut(replies, bot_user_id=, event_type=)` | Keep the replies from the last recorded cut |
| `drop_older_turns(replies, bot_user_id=, attempt=)` | Drop the oldest turns for one try |

## License

MIT
