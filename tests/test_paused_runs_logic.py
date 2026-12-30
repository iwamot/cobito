from __future__ import annotations

from itertools import product

from cobito import PAUSED_RUN_KEY_PREFIX
from cobito._paused_runs_logic import (
    NotAPausedRunError,
    paused_run_content,
    paused_run_key,
    read_paused_run,
)


def test_every_run_has_a_key_of_its_own_under_the_one_prefix():
    runs = ["1", "2", "0c0fd6a4-6c4f-4c0b-9f6e-0a5d8a6f2b11"]
    keys = [paused_run_key(run) for run in runs]
    assert len(set(keys)) == len(runs)
    for run, key in zip(runs, keys, strict=True):
        assert key.startswith(PAUSED_RUN_KEY_PREFIX)
        assert key.endswith(f"{run}.json")


def test_a_run_is_read_back_as_it_was_kept():
    values = [None, True, 0, 1.5, "", "日本\n", "\ud800", [], {}, ["a"], {"a": 1}]
    for value, other in product(values, repeat=2):
        for run in (value, [value, other], {"a": value, "日本": {"b": other}}):
            content = paused_run_content(run)
            assert isinstance(content, bytes)
            assert read_paused_run(content) == run


def test_what_is_not_json_is_no_run():
    endless: list = []
    endless.append(endless)
    for run in (object(), {1, 2}, b"x", {"a": object()}, {("a",): 1}, endless):
        assert isinstance(paused_run_content(run), NotAPausedRunError)
    for content in (b"", b"abc", b"{", b"\xff", b"[" * 100_000):
        assert isinstance(read_paused_run(content), NotAPausedRunError)
