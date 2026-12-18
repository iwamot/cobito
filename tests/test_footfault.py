"""The runs `footfault.cases` makes, for plain and for async code."""

import asyncio
from types import ModuleType

import pytest
from footfault import Boundary, cases, raises, returns


class Refused(Exception):
    pass


def module(**functions: object) -> ModuleType:
    """A module standing for the outside world, holding `functions`."""
    outside = ModuleType("outside")
    outside.__dict__.update(functions)
    return outside


def test_each_call_fails_alone_in_every_way_after_a_run_with_none_failing():
    outside = module(read=lambda key: "real", write=lambda key: None)
    read = Boundary(
        outside,
        "read",
        answer=lambda key: key.upper(),
        failures=[
            raises(Refused),
            returns("empty", lambda: ""),
        ],
    )
    write = Boundary(
        outside,
        "write",
        answer=lambda key: True,
        failures=[
            returns("not written", lambda: False),
        ],
    )

    def target() -> list[object]:
        got = []
        for key in ("a", "b"):
            try:
                got.append(outside.read(key))
            except Refused:
                got.append("refused")
        got.append(outside.write("c"))
        return got

    runs = list(cases(target, [read, write]))

    assert [(str(r), r.result) for r in runs] == [
        ("no call failing", ["A", "B", True]),
        ("call #0 to outside.read failing with Refused()", ["refused", "B", True]),
        ("call #0 to outside.read failing with empty", ["", "B", True]),
        ("call #1 to outside.read failing with Refused()", ["A", "refused", True]),
        ("call #1 to outside.read failing with empty", ["A", "", True]),
        ("call #2 to outside.write failing with not written", ["A", "B", False]),
    ]
    assert [c.args for c in runs[0].calls] == [("a",), ("b",), ("c",)]
    # Every run leaves the real functions in place.
    assert outside.read("x") == "real"


def test_async_boundaries_and_targets_run_on_an_event_loop():
    async def real(key: str) -> str:
        return "real"

    async def answer(key: str) -> str:
        await asyncio.sleep(0)
        return key.upper()

    outside = module(read=real)
    read = Boundary(
        outside,
        "read",
        answer=answer,
        failures=[
            raises(Refused),
            returns("empty", lambda: ""),
        ],
    )

    async def target() -> list[str]:
        got = []
        for key in ("a", "b"):
            try:
                got.append(await outside.read(key))
            except Refused:
                got.append("refused")
        return got

    runs = list(cases(target, [read]))

    assert [r.result for r in runs] == [
        ["A", "B"],
        ["refused", "B"],
        ["", "B"],
        ["A", "refused"],
        ["A", ""],
    ]
    assert outside.read is real


def test_an_escaping_exception_names_the_failing_call():
    outside = module(read=lambda: "real")
    read = Boundary(outside, "read", answer=lambda: "ok", failures=[raises(Refused)])

    with pytest.raises(Refused) as caught:
        list(cases(lambda: outside.read(), [read]))

    assert caught.value.__notes__ == [
        "footfault: call #0 to outside.read failing with Refused()"
    ]
    assert outside.read() == "real"
