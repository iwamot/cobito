"""Pure logic for reading a Slack thread as a conversation.

What each reply says, as the model is given it: the reply read as the
Markdown it shows (the `slack-as-markdown` package's), the files it shows
named under it, everyone else's words behind their speaker's name, and
every mention turned into the name it points at. Looking the names up is
I/O (`cobito._names_service`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import TypeGuard

from slack_as_markdown import message_as_markdown

from cobito._events_logic import is_own_post

# What Slack calls a person or an app. Anything else standing where one
# does is a name already — an incoming webhook posts under one.
_SLACK_ID = re.compile(r"[UW][A-Z0-9]{2,}")

# A mention of a person or an app, in Slack's form.
_MENTION = re.compile(r"<@([UW][A-Z0-9]{2,})>")


# What marks the opening of an answer to a request from outside Slack.
OPENING_METADATA = {"event_type": "cobito_opening", "event_payload": {}}


def is_opening_post(reply: dict, bot_user_id: str | None) -> bool:
    """
    Tell whether a reply is the opening of an answer the bot was asked for
    from outside Slack.

    Its metadata says so, or else its place does: the bot replies in threads
    only, so a thread's parent that the bot posted is not a reply. The place
    tells an opening from before they were marked.

    Args:
        reply (dict): A Slack reply, read with its metadata.
        bot_user_id (str | None): The bot's own user ID.

    Returns:
        bool: True if it is one.
    """
    if not is_own_post(bot_user_id, reply):
        return False
    metadata = reply.get("metadata")
    marked = (
        isinstance(metadata, dict)
        and metadata.get("event_type") == OPENING_METADATA["event_type"]
    )
    thread_ts = reply.get("thread_ts")
    return marked or (thread_ts is not None and thread_ts == reply.get("ts"))


def is_bot_reply(reply: dict, bot_user_id: str | None) -> bool:
    """
    Tell whether a reply is what the bot itself said.

    An opening post (`is_opening_post`) is not: the bot posted it, but its
    words came from outside Slack, so it goes to the model as a user message.

    Args:
        reply (dict): A Slack reply.
        bot_user_id (str | None): The bot's own user ID.

    Returns:
        bool: True if it is the bot's. Without a bot ID, nothing is.
    """
    return is_own_post(bot_user_id, reply) and not is_opening_post(reply, bot_user_id)


def start_on_a_person(replies: list[dict], *, bot_user_id: str | None) -> list[dict]:
    """
    Leave out the bot's replies a conversation would open on.

    What they answer is gone, and some models refuse a conversation that
    opens on an assistant message. The newest reply is always kept.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        bot_user_id (str | None): The bot's own user ID.

    Returns:
        list[dict]: The replies from the first that is not the bot's.
    """
    for index, reply in enumerate(replies):
        if not is_bot_reply(reply, bot_user_id):
            return replies[index:]
    return replies[-1:]


def build_reply_text(
    reply: dict,
    *,
    bot_user_id: str | None,
    display_names: Mapping[str, str] | None = None,
    rewrite: Callable[[str], str] | None = None,
) -> str:
    """
    Say what a reply contributes to the conversation, as Markdown.

    Args:
        reply (dict): A Slack reply.
        bot_user_id (str | None): The bot's own user ID.
        display_names (Mapping[str, str] | None): Names by Slack ID.
            Whoever is not in it is named by their ID.
        rewrite (Callable[[str], str] | None): Applied to the reply's words
            before its speaker is put in front of them, with mentions still
            in Slack's form (`<@U0123>`), e.g. to mask what the model should
            not see.

    Returns:
        str: What the bot posted as its blocks read, everyone else's as they
            typed it behind their name, or alone when it has no speaker.
            Empty only for a post of the bot's that says nothing, or for one
            with no speaker that says nothing.
    """
    return _named(_said(reply, bot_user_id, rewrite), display_names or {})


def collect_user_ids(
    replies: list[dict],
    *,
    bot_user_id: str | None,
    rewrite: Callable[[str], str] | None = None,
) -> set[str]:
    """
    Find the people and apps a thread mentions.

    Read from what each reply will say, so that whoever ends up in the
    conversation is looked up and nobody else is.

    Args:
        replies (list[dict]): Slack replies in chronological order.
        bot_user_id (str | None): The bot's own user ID.
        rewrite (Callable[[str], str] | None): The same as given to
            `build_reply_text`.

    Returns:
        set[str]: The Slack IDs mentioned anywhere in them — every reply's
            sender among them, since a reply is prefixed with its own.
    """
    found: set[str] = set()
    for reply in replies:
        found.update(_MENTION.findall(_said(reply, bot_user_id, rewrite)))
    return found


def pick_display_name(user: object) -> str | None:
    """
    Pick a human-readable name from a users.info user object.

    Args:
        user (object): The `user` value of a users.info response.

    Returns:
        str | None: The profile display name, falling back to the profile
            real name, then the top-level real name and username; None when
            nothing usable is present.
    """
    if not isinstance(user, dict):
        return None
    profile = user.get("profile")
    if isinstance(profile, dict):
        for key in ("display_name", "real_name"):
            name = profile.get(key)
            if isinstance(name, str) and name:
                return name
    for key in ("real_name", "name"):
        name = user.get(key)
        if isinstance(name, str) and name:
            return name
    return None


def _said(
    reply: dict, bot_user_id: str | None, rewrite: Callable[[str], str] | None
) -> str:
    """Say what a reply contributes, with its mentions still in Slack's form."""
    spoken = _with_file_names(reply, message_as_markdown(reply))
    if rewrite is not None:
        spoken = rewrite(spoken)
    if is_own_post(bot_user_id, reply):
        # Whitespace alone says nothing, and Anthropic's models refuse a
        # text block that holds nothing else.
        return spoken if spoken.strip() else ""
    return _behind_speaker(reply, spoken)


def _behind_speaker(reply: dict, text: str) -> str:
    """Put a reply's speaker in front of its words.

    An ID goes as the mention that `_named` goes on to name, and anything
    else as the name it already is: an incoming webhook posts under one. A
    reply with no speaker at all, such as a request an app hands over on
    nobody's behalf, is its words alone.
    """
    speaker = reply.get("user", reply.get("username"))
    if not isinstance(speaker, str):
        return text
    if _SLACK_ID.fullmatch(speaker):
        return f"<@{speaker}>: {text}"
    return f"@{speaker}: {text}"


def awaits_file_info(file: object) -> TypeGuard[dict]:
    """
    Tell whether a file is known by its ID alone until it is looked up.

    Slack sends an event about a file first shared in a Slack Connect channel
    without saying anything of the file but its ID, and has the app ask
    `files.info` for the rest. A thread read from Slack has it all.

    Args:
        file (object): An entry of a post's `files`.

    Returns:
        bool: True if `files.info` is to be asked about it.
    """
    return isinstance(file, dict) and file.get("file_access") == "check_file_info"


def _with_file_names(reply: dict, spoken: str) -> str:
    """
    Name the files a reply shows, under what it said.

    A thread shows a file by name whether or not its bytes are anywhere the
    model can read them, so the name travels either way: an image a person
    sent reaches the model as the picture and nothing else, and a file
    nobody downloaded — one an app uploaded, one of a kind not taken, one
    too large for the request — would otherwise not reach it at all.
    """
    shown = "\n".join(_file_lines(reply))
    return "\n\n".join(part for part in (spoken, shown) if part)


def _file_lines(reply: dict) -> list[str]:
    """
    Name the files a reply shows, in the order it shows them.

    A file is shown under its title, which is its file name unless someone
    gave it one of its own; where the two differ, the thread shows the
    title and the name is what the file downloads as, so both travel. One
    that could not be looked up goes by its ID, as people do, so that the
    conversation still says a file is there. Any other file Slack names in
    neither field is left out.
    """
    files = reply.get("files")
    if not isinstance(files, list):
        return []
    lines = []
    for file in files:
        if not isinstance(file, dict):
            continue
        name = file.get("name")
        title = file.get("title")
        name = name if isinstance(name, str) and name else ""
        title = title if isinstance(title, str) and title else ""
        if title and name and title != name:
            lines.append(f"[file: {title} ({name})]")
        elif title or name:
            lines.append(f"[file: {title or name}]")
        elif awaits_file_info(file):
            lines.append(f"[file: {file['id']}]")
    return lines


def _named(said: str, display_names: Mapping[str, str]) -> str:
    """
    Say who a reply names, in words rather than in Slack's mentions.

    A Slack ID means nothing to a model, and a thread shows nobody by one:
    it shows the names, and so should the conversation the model is given.
    An ID that resolves to no name is still written as a name — the ID
    itself — because of the second thing this does.

    It takes the mention syntax off: `<@U0123>` copied out of the history
    into a reply posts as a real mention and notifies somebody, where
    `@iwamot` is only ever text.
    """
    return _MENTION.sub(lambda match: f"@{display_names.get(match[1], match[1])}", said)
