from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from itertools import product

from cobito._resend_logic import (
    _is_ts,
    _latest_cut,
    _ts_key,
    apply_history_cut,
    drop_older_replies,
    history_cut_metadata,
    next_try,
)
from cobito._thread_logic import OPENING_METADATA

BOT = "UBOT000001"
EVENT = "app_history"
PERSON = "UPERSON001"


def _reply(ts: str, user: str = PERSON, **extra) -> dict:
    return {"ts": ts, "user": user, "text": ts, **extra}


# --- history_cut_metadata / apply_history_cut ---------------------------------

# Read as text, "10.5" would come before "8.5" and "9.5".
TIMES = [f"{n}.500000" for n in range(8, 12)]

# Metadata a reply of the bot's can carry that is no cut of this app's.
NOT_CUTS: list[object] = [
    "not a dict",
    {"event_type": EVENT},
    {"event_type": EVENT, "event_payload": "x"},
    {"event_type": EVENT, "event_payload": {}},
    history_cut_metadata("not-a-ts", event_type=EVENT),
    history_cut_metadata("", event_type=EVENT),
    history_cut_metadata("9.500000", event_type="other"),
]


def _ts(replies: list[dict]) -> list[str]:
    return [reply["ts"] for reply in replies]


def _with_cuts(replies: list[dict], zeros: str) -> list[dict]:
    """The replies, their cuts written with this many zeros fewer."""
    changed = deepcopy(replies)
    for reply in changed:
        if "metadata" in reply:
            payload = reply["metadata"]["event_payload"]
            payload["oldest_ts"] = payload["oldest_ts"].removesuffix(zeros)
    return changed


def _cut_threads():
    """Threads of up to 4 replies: a person's, one that carries a cut as the
    bot's would, and the bot's, plain or cutting at any reply up to its own."""
    for count in range(1, 5):
        kinds = [
            [
                (PERSON, None),
                (PERSON, 0),
                (BOT, None),
                *((BOT, cut) for cut in range(place + 1)),
            ]
            for place in range(count)
        ]
        for authors in product(*kinds):
            replies = []
            for ts, (user, cut) in zip(TIMES, authors, strict=False):
                extra = (
                    {}
                    if cut is None
                    else {
                        "metadata": history_cut_metadata(TIMES[cut], event_type=EVENT)
                    }
                )
                replies.append(_reply(ts, user, **extra))
            yield replies, authors


def test_the_newest_cut_the_bot_recorded_decides_where_the_thread_starts():
    for replies, authors in _cut_threads():
        before = deepcopy(replies)
        cuts = [cut for user, cut in authors if user == BOT and cut is not None]

        kept = apply_history_cut(replies, bot_user_id=BOT, event_type=EVENT)

        assert replies == before
        if not cuts:
            assert kept == replies
        else:
            # Then on to the first person's, or the newest reply without one.
            starts = [
                place
                for place in range(cuts[-1], len(replies))
                if authors[place][0] == PERSON
            ]
            assert kept == replies[starts[0] if starts else -1 :], authors
        # A timestamp is a time, however many digits it is written with.
        for short in (_with_cuts(replies, "0" * n) for n in (1, 5)):
            again = apply_history_cut(short, bot_user_id=BOT, event_type=EVENT)
            assert _ts(again) == _ts(kept)
        # Without a bot ID, no cut is anyone's.
        assert apply_history_cut(replies, bot_user_id=None, event_type=EVENT) == replies


def test_metadata_that_is_not_a_cut_of_this_apps_changes_nothing():
    for metadata, (replies, _) in product(NOT_CUTS, _cut_threads()):
        last = _reply("20.500000", BOT)
        assert (
            apply_history_cut(
                [*replies, {**last, "metadata": metadata}],
                bot_user_id=BOT,
                event_type=EVENT,
            )[:-1]
            == (
                apply_history_cut([*replies, last], bot_user_id=BOT, event_type=EVENT)[
                    :-1
                ]
            )
        )


# --- drop_older_replies -------------------------------------------------------

# How many of the older replies the dropping tries drop in all, as the spec
# says: the Fibonacci numbers without the repeated 1.
SPEC_TOTALS = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 610, 987, 1597]


def _tries(replies: list[dict]) -> list[list[dict]]:
    """Every dropping try's result, until the tries say there is no more."""
    results = []
    before = deepcopy(replies)
    for attempt in range(1, 50):
        result = drop_older_replies(replies, bot_user_id=BOT, attempt=attempt)
        assert replies == before
        if result is None:
            return results
        results.append(result)
    raise AssertionError("the tries never ended")


def _threads():
    """Threads of 1 to 7 replies, with every order of who wrote them: a
    person, the bot, or the bot opening for a request from outside Slack."""
    for count in range(1, 8):
        for kinds in product("PBO", repeat=count):
            yield (
                [
                    _reply(
                        f"{i}.0",
                        PERSON if kind == "P" else BOT,
                        **({"metadata": OPENING_METADATA} if kind == "O" else {}),
                    )
                    for i, kind in enumerate(kinds, 1)
                ],
                "".join(kinds),
            )


def test_every_try_sends_less_and_never_opens_on_the_bots_own_words():
    for replies, kinds in _threads():
        tries = _tries(replies)
        for result in tries:
            assert result == replies[len(replies) - len(result) :]
            assert kinds[len(replies) - len(result)] != "B"
        lengths = [len(replies), *(len(result) for result in tries)]
        assert lengths == sorted(set(lengths), reverse=True), kinds


def test_the_tries_go_on_until_what_is_asked_opens_the_conversation():
    for replies, kinds in _threads():
        # What is asked is the newest person's, or an opening without one: an
        # opening posted after it is not what is being answered.
        asked = kinds.rfind("P") if "P" in kinds else kinds.rfind("O")
        tries = _tries(replies)
        if asked > 0:
            assert tries[-1] == replies[asked:], kinds
        else:
            assert tries == []


def test_a_try_drops_the_next_number_and_the_bots_replies_after_it():
    for replies, kinds in _threads():
        asked = kinds.rfind("P") if "P" in kinds else kinds.rfind("O")
        places = [p for p, kind in enumerate(kinds[: asked + 1]) if kind != "B"]
        # The first reply that can open from each number on; a number that
        # comes to the same as the one before is passed over.
        starts = [
            next((p for p in places if p >= total), asked) for total in SPEC_TOTALS
        ]
        dropped = [len(replies) - len(result) for result in _tries(replies)]
        assert dropped == ([] if asked <= 0 else sorted(set(starts))), kinds


def test_among_people_the_tries_drop_the_fibonacci_numbers_in_all():
    for count in (*range(1, 30), 1000):
        older = count - 1
        dropped = [
            count - len(result)
            for result in _tries([_reply(f"{i}.0") for i in range(count)])
        ]
        expected = [min(older, total) for total in SPEC_TOTALS]
        # The tries go on until every older reply is gone, and no further.
        assert dropped == (expected[: expected.index(older) + 1] if older else [])


# --- next_try -----------------------------------------------------------------


def _sent(replies: list[dict]) -> list[tuple[list[dict], dict | None]]:
    """What each try sends when all of them fail."""
    results = []
    before = deepcopy(replies)
    for failed in range(50):
        result = next_try(replies, bot_user_id=BOT, event_type=EVENT, failed=failed)
        assert replies == before
        if result is None:
            return results
        results.append(result)
    raise AssertionError("the tries never ended")


def test_a_conversation_is_sent_whole_twice_and_then_by_every_dropping_try():
    for replies, kinds in _threads():
        sent = _sent(replies)

        assert sent[:2] == [(replies, None)] * 2
        assert [kept for kept, _ in sent[2:]] == _tries(replies), kinds


def test_the_next_turn_starts_from_what_a_shortened_try_sent():
    for replies, kinds in _threads():
        for kept, metadata in _sent(replies)[2:]:
            answer = _reply("20.0", BOT, metadata=metadata)
            following = apply_history_cut(
                [*replies, answer], bot_user_id=BOT, event_type=EVENT
            )
            assert following == [*kept, answer], kinds


# --- the parts of reading a cut, each on its own ----------------------------------


def test_only_digits_around_one_dot_are_a_timestamp():
    for seconds, fraction in product(("0", "9", "1796208575"), ("0", "5", "627849")):
        assert _is_ts(seconds)
        assert _is_ts(f"{seconds}.{fraction}")
        for text in (
            f"{seconds}.",
            f".{fraction}",
            f"{seconds}.{fraction}.1",
            f"-{seconds}.{fraction}",
            f"{seconds}. {fraction}",
            f"p{seconds}{fraction}",
        ):
            assert not _is_ts(text)
    assert not _is_ts("")


def test_timestamps_are_in_the_order_of_the_moments_they_name():
    texts = [
        "0",
        "8.5",
        "8.500000",
        "8.500001",
        "9",
        "9.000000",
        "9.05",
        "10.5",
        "1796208575.627849",
    ]
    for one, other in product(texts, repeat=2):
        assert (_ts_key(one) < _ts_key(other)) is (Decimal(one) < Decimal(other))
        assert (_ts_key(one) == _ts_key(other)) is (Decimal(one) == Decimal(other))


def test_the_latest_cut_is_that_of_the_bots_newest_reply_with_one():
    def said(user: str, metadata: object) -> dict:
        return _reply("1.0", user, metadata=metadata)

    cuts = {at: history_cut_metadata(f"{at}.000000", event_type=EVENT) for at in (3, 7)}
    posts = [
        *((said(BOT, cut), at) for at, cut in cuts.items()),
        (said(PERSON, cuts[3]), None),
        *((said(BOT, metadata), None) for metadata in NOT_CUTS),
    ]
    for count in range(4):
        for thread in product(posts, repeat=count):
            replies = [reply for reply, _ in thread]
            found = [at for _, at in thread if at is not None]
            latest = _latest_cut(replies, BOT, EVENT)
            assert latest == ((found[-1], 0) if found else None)
            assert _latest_cut(replies, None, EVENT) is None
