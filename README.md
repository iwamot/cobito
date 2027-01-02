# cobito

[![pypi](https://img.shields.io/pypi/v/cobito.svg)](https://pypi.org/project/cobito/)
[![python](https://img.shields.io/pypi/pyversions/cobito.svg)](https://pypi.org/project/cobito/)

Turn a Slack thread into a conversation for your AI agent, and stream the agent's reply back into the thread.

cobito is the Slack side of an agent bot, kept apart from how the bot calls its model or agent. It streams a reply of any length with Slack's chat streaming, shows tool calls as tasks in the reply, marks the post being worked on, reads the thread with names in place of mentions and the files people attach, keeps it within one request, makes a conversation smaller when the agent cannot take it, and asks people a form when the agent needs their answer to go on.

## Install

```sh
pip install cobito
```

cobito is asynchronous and works with slack-sdk's `AsyncWebClient`, as Bolt's `AsyncApp` hands it to listeners.

## Usage

### Deciding whether to answer, and reading the conversation

`is_addressed_to_bot` tells whether a post is meant for the bot: it mentions the bot, it is in a DM with the bot, or it is in a thread whose parent post mentions the bot or was made by the bot, so that people can carry on a thread the bot started without mentioning it. `is_post_mentioned` and `is_post_in_dm` tell the first two on their own, for what only a person who turned to the bot directly should get. `get_replies` reads the conversation the post belongs to: the whole thread (its newest 1000 replies, with message metadata), or the post alone when it is outside a thread. Slack tells a file first shared in a Slack Connect channel by its ID alone when it sends the post, so `get_replies` looks such a file up with `files.info`, which needs the `files:read` scope; one that cannot be looked up is named by its ID. Replies go in the thread `determine_thread_ts_to_reply` gives. A `ParentMentions` remembers which threads' parent posts make them the bot's, so a busy thread is not looked up on every reply; make one per bot and keep it.

```python
from cobito import (
    ParentMentions,
    determine_thread_ts_to_reply,
    get_replies,
    is_addressed_to_bot,
    is_post_from_bot,
)

parent_mentions = ParentMentions()  # once, at startup

if is_post_from_bot(payload):
    return
if not await is_addressed_to_bot(
    client,
    payload,
    channel_id=channel_id,
    bot_user_id=bot_user_id,
    parent_mentions=parent_mentions,
):
    return
thread_ts = determine_thread_ts_to_reply(payload)
if thread_ts is None:
    return
replies = await get_replies(client, payload, channel_id=channel_id, user_id=user_id)
```

### Streaming a reply

`streamed_reply` streams a reply into the thread and sees to how it ends. Put everything the reply takes in the block, reading the conversation included. However the block ends, the thread then shows the whole reply, or as much of it as there is and a note saying why:

- When the block ends, the reply is finished, if `stop` has not finished it yet.
- When the block fails, the reply ends with a note, and the exception goes on. The note is `REPLY_FAILURE_TEXT` unless `note_for` words another for the exception.
- When the block is cancelled, as asyncio does to every task as the app stops, the reply ends with `SHUTDOWN_TEXT`. One that had only to be closed is closed without it.

```python
from cobito import REPLY_FAILURE_TEXT, TIMEOUT_TEXT, ToolUse, streamed_reply, tool_chunks


def note_for(error):
    return TIMEOUT_TEXT if isinstance(error, TimeoutError) else REPLY_FAILURE_TEXT


search = ToolUse(name="search", tool_use_id="t1")

async with streamed_reply(
    client,
    channel=channel_id,
    thread_ts=thread_ts,
    recipient_team_id=team_id,
    recipient_user_id=user_id,
    buffer_size=256,
    note_for=note_for,
) as stream:
    ...  # read the conversation
    await stream.append(chunks=tool_chunks(started=search))
    await stream.append(chunks=tool_chunks(completed=search))
    await stream.append(markdown_text="Here is what I found.")
```

The `RotatingChatStream` it gives has the append/stop surface of slack-sdk's `AsyncChatStream`. When a message nears Slack's length limit, the reply moves on to a new message in the same thread at a paragraph break, so no table is cut in two. A long code block is cut between two of its lines and opened again in the new message. The first message opens once there is enough to send, so a reply that fails before it has anything to show leaves no empty message behind, only the note.

The notes are fixed, so the frame around the conversation reads the same on every app built on cobito. Log the exception yourself: its text can carry internals, so the thread gets only the note.

### Rendering the reply's events

A reply usually arrives as events: text as the model writes it, each tool call as it starts and ends, and `Thinking` when the model starts to think. `ReplyRenderer` streams them into the `RotatingChatStream`: text as Markdown, and each tool call as a task, in progress while it runs and complete or failed once it ends. Thinking shows as a task titled "Thinking" until the model writes or calls a tool; only that the model thinks shows, never what. Text closes whatever task was still showing, and a later event of the same call can name a task that started unnamed. A `FileOutput` is uploaded into the thread as it arrives, beside the streamed message, leaving the task of the tool that made it showing; an empty one is skipped with a warning, since Slack refuses an empty upload.

```python
from cobito import FileOutput, ReplyRenderer, TextDelta, ToolResult, ToolUse

renderer = ReplyRenderer(stream)
async for event in my_events():  # TextDelta, ToolUse, Thinking, ToolResult, and FileOutput
    await renderer.handle(event)
await renderer.finish()
```

Events of kinds your app adds, such as an error the agent streams, are yours to handle before passing the rest on.

### Marking the post being worked on

`waiting_reaction` has the post marked with :eyes: while the block runs. Put it inside `streamed_reply`, so that the app stopping while the mark is put is told in the thread too.

```python
from cobito import streamed_reply, waiting_reaction

async with (
    streamed_reply(client, channel=channel_id, ...) as stream,
    waiting_reaction(client, channel_id=channel_id, message_ts=message_ts),
):
    ...  # reply
```

A call that fails is let go: without the `reactions:write` scope the post goes unmarked.

### Reading the thread as a conversation

`build_reply_text` reads a reply as the text the model is given: the Markdown it shows, the files it shows named under it as `[file: name]`, and everyone but the bot behind their name. Mentions of people and apps are written as `@name`, so a mention copied back into a reply never notifies anyone. `collect_user_ids` finds who a thread mentions, and `DisplayNames.fetch` looks up what they are called through `users.info`. A `DisplayNames` remembers the names it found and the IDs that have none, but not lookups that failed for a passing reason, and stops looking up without the `users:read` scope; make one per bot and keep it.

```python
from cobito import DisplayNames, build_reply_text, collect_user_ids

display_names = DisplayNames()  # once, at startup

names = await display_names.fetch(
    client, collect_user_ids(replies, bot_user_id=bot_user_id)
)
texts = [
    build_reply_text(reply, bot_user_id=bot_user_id, display_names=names)
    for reply in replies
]
```

`masks` puts something else in place of what the model should not see: compiled patterns, each with what stands in for what it finds. They are applied to a reply's words before the speaker and names are put in, with mentions still in Slack's form (`<@U0123>`):

```python
import re

masks = [(re.compile(r"\S+@\S+"), "[EMAIL]")]
text = build_reply_text(
    reply, bot_user_id=bot_user_id, display_names=names, masks=masks
)
```

### Reading files from the thread

`select_files` picks the files people attached to the thread, newest first, within what Amazon Bedrock Converse takes in one request: 20 images, 5 documents, and 1 video, each under a size limit (`MAX_BYTES_BY_MODALITY`). Only files on Slack's own host (`https://files.slack.com`) are picked, since the bot token goes with each download; a file an app keeps outside Slack is still named in the conversation. Nothing is selected without the `files:read` scope. `fetch_files` downloads them, retrying what a retry can clear, and hands each one base64-encoded to a function that shapes it for your model.

```python
from cobito import fetch_files, parse_file_input_modalities, select_files

allowed = parse_file_input_modalities("image,document")  # e.g. from FILE_INPUT_MODALITIES
if isinstance(allowed, ValueError):
    raise allowed

selections = select_files(
    replies,
    bot_user_id=bot_user_id,
    bot_scopes=authorize_result.bot_scopes,
    allowed_modalities=allowed,
)
files = await fetch_files(
    selections,
    bot_token=bot_token,
    build=lambda selection, data_base64: {
        "format": selection.format,
        "data": data_base64,
    },
)
```

`files` maps each Slack file ID to what `build` returned. A selection's `format` is a key of `CONVERSE_FORMATS`, and its `modality` is `image`, `document`, or `video`.

To download a file once instead of on every reply, pass `cache=` what `s3_file_cache` opens, which keeps a copy of each file in an Amazon S3 bucket. It reads and writes through an S3 client you make, such as boto3's. Open one for each reply. A copy is kept without holding up the reply, and leaving the block waits for those not kept yet: a process that stops after the reply, as AWS Lambda freezes one, would cut them short.

```python
import boto3
from cobito import s3_file_cache

s3 = boto3.client("s3")

async with s3_file_cache(s3, bucket="my-bucket", team_id=team_id) as cache:
    files = await fetch_files(selections, bot_token=bot_token, build=build, cache=cache)
    ...  # send the conversation and stream the reply
```

A copy is kept under `slack-files/<team ID>/<file ID>/<file name>` (`FILE_KEY_PREFIX`), with the file's media type as its Content-Type, and only after the file passed the checks a download goes through. Files whose content can change under the same ID, such as snippets, have `editable` set and always come from Slack. A copy that cannot be read or kept is logged and costs only a download; it never fails a reply.

The client needs `s3:GetObject` and `s3:PutObject` on `slack-files/*`, and `s3:ListBucket` on the bucket for that prefix: without it, S3 answers a file not kept yet with AccessDenied rather than NoSuchKey, and each is logged as a failure. Nothing deletes the copies, so give the bucket a lifecycle rule that expires `slack-files/`.

To keep copies somewhere else, pass any object with the two methods of `FileCache`.

### Keeping a thread within one request

`compact_to_payload_budget` cuts a thread down to what one request holds before anything is downloaded, working from Slack's size metadata. It drops from the oldest end: an older message's attachments, last attached first, then the message itself, then on to the next. The bot's replies that would then open the thread go too. The newest reply is always kept. `file_overhead_bytes` is what the JSON around one file adds in your request shape, at most.

A file several replies list is attached to each of them, so it counts once per reply against the per-request limits. Where that passes a limit, files go in the same order until it fits, and no message goes for it.

```python
from cobito import compact_to_payload_budget

replies, selections = compact_to_payload_budget(
    replies,
    selections,
    bot_user_id=bot_user_id,
    display_names=names,
    file_overhead_bytes=320,
)
```

The ceiling is `MAX_PAYLOAD_BYTES` (30,000,000), a little under what Amazon Bedrock Converse takes in one request; pass `max_payload_bytes` to change it, and `masks` if you pass them to `build_reply_text`. `reply_payload_bytes` and `file_payload_bytes` give the estimates it adds up.

### Resending a conversation that is too long

When the agent fails before sending anything back, the conversation may have been more than its model takes. `send_with_resend` sends it once more as it was, then drops the oldest replies, as many in all as the Fibonacci numbers say: 1, then 2, 3, 5, 8, and so on. A conversation grows a reply or two at a time, so one that overflows has usually only just gone past what fitted before, and a reply or two puts it back, while a failure no shorter conversation avoids gives up after a few tries. The newest reply is always kept. What is sent opens on a person's reply: the bot's replies that a try would open on go with it. A failure after anything arrived is not resent, since the reply has started.

You hand over how to send the conversation once. It gets the replies to send, the message metadata for the reply (set when the conversation was cut), and an `Arrival` to pass the reply's events through:

```python
from contextlib import aclosing

from cobito import apply_history_cut, send_with_resend

EVENT_TYPE = "my_bot_history"

replies = apply_history_cut(replies, bot_user_id=bot_user_id, event_type=EVENT_TYPE)


async def send(sent, metadata, arrival):
    # call_my_agent and stream_reply are yours: one calls the model or agent,
    # the other renders its events into the RotatingChatStream.
    async with aclosing(call_my_agent(sent)) as events:
        await stream_reply(stream, arrival.watch(events), metadata=metadata)


await send_with_resend(  # in the block of streamed_reply
    replies,
    send,
    bot_user_id=bot_user_id,
    event_type=EVENT_TYPE,
    resendable=lambda error: not isinstance(error, TimeoutError),
)
```

The metadata is `history_cut_metadata`; put it on the reply's last message (`stop(metadata=...)`), and `apply_history_cut` reads it back from the thread, so the next turn starts from what fitted. `get_replies` reads the thread with the metadata. The event type is yours to name; a cut recorded under another type is ignored. `resendable` leaves out failures no shorter conversation can avoid, and `counts` leaves out events that should not count as the reply having started, such as an error the agent streams as an event.

### Answering a request from outside Slack

A request can reach the bot without anyone mentioning it, as a message on a queue: a JSON object with `channel` and `prompt`, and optionally `slack_message` and `thread_ts`. `parse_queued_request` reads it as a `QueuedRequest`, and returns a `NotARequestError` (a `ValueError`) for a body that is not one, which no later try reads differently. `post_opening` posts the answer's opening — `slack_message` as Markdown, or the prompt when there is none — at the top of the channel, or into the thread the request names, and returns the thread to stream the reply into. Stream it there as you would a reply to a mention. `add_request` puts the prompt after the thread's replies, as a message from nobody in particular: whoever sends it is no Slack user anything can verify, so a request names none.

```python
from cobito import (
    NotARequestError,
    add_request,
    get_replies,
    parse_queued_request,
    post_opening,
)

request = parse_queued_request(body)
if isinstance(request, NotARequestError):
    return
thread_ts = await post_opening(client, request)
replies = await get_replies(
    client, {"thread_ts": thread_ts}, channel_id=request.channel, user_id=bot_user_id
)
replies = add_request(replies, request, bot_user_id=bot_user_id)
```

The opening post stays in the thread, and since the bot made it, people carry the thread on without mentioning the bot. Its words came from outside Slack, so `is_bot_reply` does not take it for the bot's own: give it to the model as a user message. `post_opening` marks it in its message metadata, which `get_replies` reads; a thread's parent that the bot posted counts as one without the mark. With a `slack_message`, the prompt is not posted, so later turns read the `slack_message` alone. Slack takes about 12,000 characters in one post, so a longer prompt needs one.

`poll_queue` takes the requests off an Amazon SQS FIFO queue and answers each with `answer`, until cancelled. You make the SQS client, such as boto3's, so the AWS SDK, the credentials and the region are yours; cobito does not depend on them. `answer` gets the request and the thread, streams the reply there, and reports its own failures in the thread:

```python
import asyncio

import boto3
from cobito import poll_queue, queue_region


async def answer(request, thread_ts):
    ...  # stream the reply into thread_ts, the request added with add_request


region = queue_region(queue_url)
if isinstance(region, ValueError):
    raise region
sqs = boto3.client("sqs", region_name=region)
# asyncio.run cancels it as the app stops, and waits for it.
polling = asyncio.create_task(poll_queue(sqs, queue_url, client, answer))
```

`queue_region` reads the region from the queue URL, so the client reaches the queue wherever it is, and returns a `ValueError` for a URL that is not an SQS queue's. A queued request comes with none of the context a Slack event carries, so read what the answer needs once, before polling: `scopes_from_header` reads the bot's scopes from the `x-oauth-scopes` header of a call such as `auth.test`.

A receive waits up to 20 seconds, so a request is taken up as soon as it arrives. A message stays hidden while it is answered, renewed for as long as that takes, so the requests in one FIFO message group are answered in the order they were sent. It comes off the queue once the opening is posted and the answer has run, whether or not the answer succeeded, so a failed answer is not tried again; a message whose opening could not be posted is left for the queue to deliver again, as is one being answered when polling is cancelled, and one that is not a request is dropped. Give the queue a dead-letter queue (`maxReceiveCount`) for messages that keep failing. Where the messages arrive some other way, such as an AWS Lambda SQS trigger, `answer_queued_message` does the same for one message and tells whether it is done with.

### Asking a form

An agent can stop to ask for an answer in a given shape: an MCP server's elicitation asks with a JSON Schema object (`requestedSchema`), and so can an AG-UI interrupt (`responseSchema`). `parse_form` reads such a schema as a `Form`, or returns a `ValueError` saying why a message cannot ask it, such as a field with more than `MAX_FORM_CHOICES` (100) options or of a type with no input. A form that cannot be asked whole is not asked in part, so give the reason back to the agent instead. A schema whose `properties` are empty asks for approval alone, and reads as a `Form` without fields: only your buttons are shown, and `read_form` gives an empty answer.

```python
from cobito import FormButton, build_form_blocks, parse_form

form = parse_form(schema)
if isinstance(form, ValueError):
    ...  # tell the agent why it cannot be asked
blocks = build_form_blocks(
    form,
    form_id="q1",
    field_action_id="form_field",
    buttons=[
        FormButton(action_id="form_send", label="Send", value="accept", style="primary"),
        FormButton(action_id="form_decline", label="Decline", value="decline", style="danger"),
    ],
)
```

Each field becomes one input block, and your buttons go under them. A boolean is a pair of radio buttons, a string with options a select, an array of options a multi-select, a date or date-time string a picker, and any other string or a number a text input. A required field's label says so, and the hint under a field says what it accepts. `form_id` starts every block_id of the form, so one message can hold several. Slack sends an action when some inputs change, so acknowledge `field_action_id` and do nothing else with it.

A button press carries what every input in the message holds, so the person can change any field until they press. `read_form` reads the press's `state` as the answer, typed as the schema says, or as the problems to fix: a required field left empty, a number that is not one, or a count, length or value outside the schema's range. Slack's picker shows a date-time in the viewer's own time zone, so pass the presser's as `time_zone` (`find_time_zone` finds it by `users.info`'s `tz`), and the answer is written in it with its offset, as the person picked it; without one, it is written in UTC. Show the problems with `show_form_problems` and wait for the next press. Once the answer is sent, `replace_form_blocks` puts a receipt in the form's place, which `describe_answer` can write. Titles, labels and what people typed show as they are, in the receipt and in the problems: `describe_answer` and `show_form_problems` escape them, so escape only what you add to the receipt yourself.

```python
from cobito import (
    describe_answer,
    find_time_zone,
    read_form,
    replace_form_blocks,
    show_form_problems,
)

zone = find_time_zone(user["tz"])
answer = read_form(form, form_id="q1", state=body["state"], time_zone=zone)
if isinstance(answer, list):
    blocks = show_form_problems(message["blocks"], form_id="q1", problems=answer)
else:
    receipt = describe_answer(form, answer)
    blocks = replace_form_blocks(message["blocks"], form_id="q1", receipt=receipt)
```

### Keeping a paused run

An app that keeps no state of its own can keep what a paused run needs to go on in the metadata of the message that asks its question. Slack keeps at most `METADATA_MAX_BYTES` (4,000) there, and posts a message whose metadata is over it without any; `metadata_bytes` measures metadata the way Slack counts it, and gives a `ValueError` for metadata that is no JSON. What does not fit can go to an Amazon S3 bucket with `S3PausedRuns`, through an S3 client you make, and the metadata names the key it gives. `store` raises a `ValueError` for a run that is no JSON value, and `load` for an object that holds none. Nothing in cobito deletes a run: give the bucket a lifecycle rule on `PAUSED_RUN_KEY_PREFIX` (`paused-runs/`), which also clears the runs nobody answers.

```python
from cobito import METADATA_MAX_BYTES, S3PausedRuns, metadata_bytes

paused_runs = S3PausedRuns(s3, bucket="my-bucket")
metadata = {"event_type": "my_question", "event_payload": {"run": run}}
if metadata_bytes(metadata) > METADATA_MAX_BYTES:
    key = await paused_runs.store(run)
    metadata = {"event_type": "my_question", "event_payload": {"run_key": key}}
```

## API

| Name | What it does |
|---|---|
| `is_retried_request(headers)` | Tell whether a request is Slack redelivering an event it sent before |
| `is_post_from_bot(payload)` | Tell whether a post was made by a bot or an app |
| `is_addressed_to_bot(client, payload, channel_id=, bot_user_id=, parent_mentions=)` | Tell whether a post is meant for the bot |
| `is_post_mentioned(bot_user_id, post)` | Tell whether a post mentions the bot |
| `is_post_in_dm(payload)` | Tell whether a post was made in a direct message with the bot |
| `ParentMentions` | Remember which threads' parent posts make them the bot's |
| `determine_thread_ts_to_reply(payload)` | Say which thread to reply in, or None when the post names neither its thread nor its own timestamp |
| `get_replies(client, payload, channel_id=, user_id=)` | Read the conversation a post belongs to |
| `build_reply_from_post(payload, user_id)` | Take a post outside a thread as the reply that opens a conversation |
| `streamed_reply(client, channel=, thread_ts=, recipient_team_id=, recipient_user_id=, buffer_size=, note_for=)` | Stream a reply into a thread, and have it end whole or with a note |
| `RotatingChatStream`, `append`, `stop`, `upload_file` | The reply it gives, which continues in a new message when one fills up or Slack closes it after 10 minutes |
| `ReplyRenderer`, `ReplyRenderer.handle(event)`, `ReplyRenderer.finish(metadata=)` | Stream a reply's text and tool events into a `RotatingChatStream` |
| `ReplyEvent`, `TextDelta`, `ToolResult`, `FileOutput` | The events it takes, with `ToolUse` and `Thinking` |
| `ToolUse`, `Thinking`, `tool_chunks(completed=, started=, error=)` | The chunks that show a tool call, or the model thinking, starting and finishing |
| `PLAN_TITLE` | The heading over the tasks |
| `waiting_reaction(client, channel_id=, message_ts=)`, `WAITING_REACTION` | Have the post being worked on marked with a reaction |
| `build_reply_text(reply, bot_user_id=, display_names=, masks=)`, `Masks` | Read a reply as the text the model is given |
| `collect_user_ids(replies, bot_user_id=, masks=)` | Find the people and apps a thread mentions |
| `DisplayNames`, `DisplayNames.fetch(client, user_ids)` | Look up what they are called, remembering what was found |
| `pick_display_name(user)` | Pick a name from a `users.info` user |
| `is_bot_reply(reply, bot_user_id)` | Tell whether a reply is what the bot itself said, which an opening post is not |
| `select_files(replies, bot_user_id=, bot_scopes=, allowed_modalities=)` | Pick the files to download from a thread |
| `fetch_files(selections, bot_token=, build=, cache=None)` | Download the picked files and shape each one |
| `FileCache` | Copies of files that `fetch_files` looks in before downloading |
| `s3_file_cache(s3, bucket=, team_id=)`, `S3FileCache`, `S3Client`, `GetObjectResponse`, `FILE_KEY_PREFIX` | Copies kept in an S3 bucket |
| `parse_file_input_modalities(value)` | Read a comma-separated list of modalities |
| `FileToFetch`, `Modality`, `CONVERSE_FORMATS`, `MAX_SLOTS_BY_MODALITY`, `MAX_BYTES_BY_MODALITY` | The selection and its limits |
| `compact_to_payload_budget(replies, selections, bot_user_id=, display_names=, file_overhead_bytes=, masks=, max_payload_bytes=, max_slots_by_modality=)` | Cut a thread down to one request |
| `reply_payload_bytes(reply, bot_user_id=, display_names=, masks=)`, `file_payload_bytes(size, overhead_bytes=)`, `MAX_PAYLOAD_BYTES` | The estimates it adds up, and its default ceiling |
| `REPLY_FAILURE_TEXT`, `TIMEOUT_TEXT`, `SHUTDOWN_TEXT` | The fixed notes for a reply that does not finish |
| `send_with_resend(replies, send, bot_user_id=, event_type=, resendable=, counts=, log_suffix=)` | Send a conversation, and again smaller each time it fails before replying |
| `Arrival` | Notes whether a reply's events have started arriving |
| `history_cut_metadata(oldest_ts, event_type=)` | The message metadata recording where a conversation was cut |
| `apply_history_cut(replies, bot_user_id=, event_type=)` | Keep the replies from the last recorded cut |
| `drop_older_replies(replies, bot_user_id=, attempt=)` | Drop the oldest replies for one try |
| `parse_queued_request(body)`, `QueuedRequest`, `NotARequestError` | Read a queued message's body as a request |
| `post_opening(client, request)`, `opening_text(request)` | Post the opening of the answer to a request, and say what it reads |
| `add_request(replies, request, bot_user_id=)` | Put a request after the thread its opening was posted in |
| `poll_queue(sqs, queue_url, client, answer, max_in_flight=)`, `QueueClient` | Answer the requests that arrive on an SQS queue, until cancelled |
| `answer_queued_message(client, body, answer)` | Answer one queued message, and tell whether it is done with |
| `queue_region(queue_url)`, `scopes_from_header(header)` | Read the region a queue URL is in, and the bot's scopes from a response header |
| `parse_form(schema)`, `Form`, `FormField`, `FormChoice`, `MAX_FORM_CHOICES` | Read a JSON Schema object as a form a message can ask |
| `build_form_blocks(form, form_id=, field_action_id=, buttons=)`, `FormButton` | Build the blocks that ask a form |
| `read_form(form, form_id=, state=, time_zone=)`, `FormValue` | Read a button press as the form's answer, or as the problems to fix |
| `find_time_zone(name)` | Find a time zone by its name, or UTC when there is none |
| `show_form_problems(blocks, form_id=, problems=)` | Show the problems under the form's buttons |
| `describe_answer(form, answer)`, `replace_form_blocks(blocks, form_id=, receipt=)` | Put a receipt of the answer in the form's place |
| `may_have_gone_through(error)` | Tell whether a failed call to Slack may have done what it was to do all the same, so that it is sent again only where repeating it does no harm |
| `metadata_bytes(metadata)`, `METADATA_MAX_BYTES` | Measure message metadata against Slack's limit |
| `S3PausedRuns(s3, bucket=)`, `S3PausedRuns.store(run)`, `S3PausedRuns.load(key)`, `PAUSED_RUN_KEY_PREFIX` | Keep paused runs that do not fit the metadata in an S3 bucket |

## License

MIT
