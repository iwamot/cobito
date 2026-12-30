from __future__ import annotations

from cobito import PAUSED_RUN_KEY_PREFIX
from cobito._paused_runs_logic import paused_run_key


def test_every_run_has_a_key_of_its_own_under_the_one_prefix():
    runs = ["1", "2", "0c0fd6a4-6c4f-4c0b-9f6e-0a5d8a6f2b11"]
    keys = [paused_run_key(run) for run in runs]
    assert len(set(keys)) == len(runs)
    for run, key in zip(runs, keys, strict=True):
        assert key.startswith(PAUSED_RUN_KEY_PREFIX)
        assert key.endswith(f"{run}.json")
