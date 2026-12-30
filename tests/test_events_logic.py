from __future__ import annotations

from itertools import product

from cobito._events_logic import (
    addressed_or_thread_to_ask,
    determine_thread_ts_to_reply,
    is_addressed_directly,
    is_own_post,
    is_post_from_bot,
    is_post_in_dm,
    is_post_mentioned,
    is_retried_request,
    thread_of,
)

BOT = "U12345"

# Who can have made a post, with the fields Slack gives it for that.
AUTHORS: dict[str, dict] = {
    "the bot": {"user": BOT, "bot_id": "B1"},
    "another app": {"user": "U99999", "bot_id": "B2"},
    "an app with no user": {"bot_id": "B2", "subtype": "bot_message"},
    "a person": {"user": "U67890"},
    "a person, saying so": {"user": "U67890", "bot_id": None},
}
PLACES: dict[str, dict] = {
    "a DM": {"channel_type": "im"},
    "a channel": {"channel_type": "channel"},
    "a group": {"channel_type": "mpim"},
    "somewhere": {},
}
TEXTS = {
    f"<@{BOT}>": True,
    f"hello <@{BOT}>, <@U99999>": True,
    "": False,
    f"hello @{BOT}": False,
    # Another user, whose ID starts as the bot's does.
    f"<@{BOT}6> hello": False,
    f"<@{BOT[:-1]}> hello": False,
}


def test_a_post_is_told_by_who_made_it_where_and_whom_it_mentions():
    for author, place, text in product(AUTHORS, PLACES, TEXTS):
        post = {**AUTHORS[author], **PLACES[place], "text": text}

        assert is_post_from_bot(post) == (not author.startswith("a person")), post
        assert is_own_post(BOT, post) == (author == "the bot"), post
        assert is_post_in_dm(post) == (place == "a DM"), post
        assert is_post_mentioned(BOT, post) == TEXTS[text], post
        # A bot that does not know its own ID recognizes nothing as its own.
        assert not is_own_post(None, post)
        assert not is_post_mentioned(None, post)


def test_no_post_is_nobodys_and_mentions_nobody():
    for bot_user_id in (BOT, None):
        assert not is_own_post(bot_user_id, None)
        assert not is_post_mentioned(bot_user_id, None)
        for text in (None, 1, [f"<@{bot_user_id}>"]):
            assert not is_post_mentioned(bot_user_id, {"text": text})
        assert not is_post_mentioned(bot_user_id, {})


def test_only_a_delivery_numbered_above_zero_is_a_retry():
    for tries, others in product(range(20), ({}, {"content-type": ["x"]})):
        headers = {**others, "x-slack-retry-num": [str(tries)]}
        assert is_retried_request(headers) == (tries > 0)
    for headers in ({}, {"content-type": ["x"]}, {"x-slack-retry-num": []}):
        assert not is_retried_request(headers)


def test_a_reply_goes_in_the_posts_thread_or_starts_one_under_it():
    for place, thread_ts, ts in product(
        PLACES.values(), (None, "1.1", "2.2", 1.1, ["1.1"]), ("2.2", "3.3")
    ):
        post = {**place, "ts": ts}
        assert determine_thread_ts_to_reply(post) == ts
        in_thread = {**post, "thread_ts": thread_ts}
        assert determine_thread_ts_to_reply(in_thread) == (
            thread_ts if isinstance(thread_ts, str) else ts
        )


def test_there_is_nowhere_to_reply_to_a_post_that_says_no_time():
    for ts, thread_ts in product((None, 1.1, ["1.1"]), (None, 2.2)):
        assert determine_thread_ts_to_reply({"ts": ts, "thread_ts": thread_ts}) is None
        assert determine_thread_ts_to_reply({"ts": ts, "thread_ts": "1.0"}) == "1.0"
    assert determine_thread_ts_to_reply({}) is None


def test_a_post_is_in_the_thread_slack_names():
    for thread_ts, thread in (("1.0", "1.0"), (None, None), (1.0, None), ({}, None)):
        assert thread_of({"ts": "2.0", "thread_ts": thread_ts}) == thread
    assert thread_of({"ts": "2.0"}) is None


def test_a_mention_or_a_dm_turns_to_the_bot_directly():
    for text, channel_type in product(("hi", "<@UBOT> hi"), ("im", "channel", "mpim")):
        payload = {"text": text, "channel_type": channel_type}
        direct = "<@UBOT>" in text or channel_type == "im"
        assert is_addressed_directly("UBOT", payload) == direct, payload
        # Nobody is mentioned when the bot's ID is unknown.
        assert is_addressed_directly(None, payload) == (channel_type == "im")


def test_a_post_that_does_not_address_the_bot_is_judged_by_its_thread_if_any():
    for place, text, thread_ts in product(PLACES, TEXTS, (None, "1.1", 1.1)):
        payload = {**PLACES[place], "text": text, "ts": "2.2", "thread_ts": thread_ts}
        told = addressed_or_thread_to_ask(BOT, payload)
        if place == "a DM" or TEXTS[text]:
            assert told is True, payload
        elif thread_ts == "1.1":
            assert told == "1.1", payload
        else:
            assert told is False, payload
    assert addressed_or_thread_to_ask(None, {}) is False
