"""Run code once per way one of its outside calls can fail.

A Boundary names a function the code calls to reach the outside world, how
to answer it when it does not fail, and the ways it fails. `cases` runs the
code once with every call answered, then once more for each call of that run
and each way its boundary fails, with only that call failing. What the code
must still do is for the caller to check on each Case.

Both kinds of function work: a boundary that is an `async def` is stood in
for by one, whose answer or failure may be a plain value or an awaitable,
and a target that returns a coroutine is run to its end on a new event loop.
"""

import asyncio
import inspect
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Failure:
    """One way a call fails: `act` stands in for the call when it fails."""

    label: str
    act: Callable[..., object]


def raises(make: Callable[[], BaseException]) -> Failure:
    """A failure that raises the exception `make` builds."""

    def act(*_: object, **__: object) -> object:
        raise make()

    return Failure(repr(make()), act)


def returns(label: str, make: Callable[[], object]) -> Failure:
    """A failure the call reports in what it returns, such as an exit code."""
    return Failure(label, lambda *_, **__: make())


# Compared by identity: two boundaries alike are still two places.
@dataclass(frozen=True, eq=False)
class Boundary:
    """`owner.name` is replaced by `answer`, or by a failure, while code runs."""

    owner: object
    name: str
    answer: Callable[..., object]
    failures: Sequence[Failure]

    def __str__(self) -> str:
        owner = getattr(self.owner, "__name__", type(self.owner).__name__)
        return f"{owner}.{self.name}"


@dataclass(frozen=True)
class Call:
    boundary: Boundary
    args: tuple[object, ...]
    kwargs: dict[str, object]


@dataclass
class Case:
    """One run: the calls it made, which one failed and how, and its result."""

    failed_at: int | None = None
    failure: Failure | None = None
    calls: list[Call] = field(default_factory=list)
    result: object = None

    @property
    def failed_call(self) -> Call | None:
        return None if self.failed_at is None else self.calls[self.failed_at]

    def __str__(self) -> str:
        if self.failed_call is None or self.failure is None:
            return "no call failing"
        return (
            f"call #{self.failed_at} to {self.failed_call.boundary}"
            f" failing with {self.failure.label}"
        )


def cases(
    target: Callable[[], object],
    boundaries: Sequence[Boundary],
    *,
    before: Callable[[], object] = lambda: None,
) -> Iterator[Case]:
    """The run with no call failing, then each run with one call failing.

    `before` runs ahead of every run, to forget what an earlier run left
    behind, such as a cache. An exception that escapes `target` is raised
    with the case it escaped from noted on it.
    """
    happy = _run(target, boundaries, before, Case())
    yield happy
    for position, call in enumerate(happy.calls):
        for failure in call.boundary.failures:
            yield _run(target, boundaries, before, Case(position, failure))


def _run(
    target: Callable[[], object],
    boundaries: Sequence[Boundary],
    before: Callable[[], object],
    case: Case,
) -> Case:
    with _replaced(boundaries, case):
        before()
        try:
            result = target()
            if inspect.iscoroutine(result):
                result = asyncio.run(result)
            case.result = result
        except Exception as error:
            error.add_note(f"footfault: {case}")
            raise
    return case


@contextmanager
def _replaced(boundaries: Sequence[Boundary], case: Case) -> Generator[None]:
    originals = [getattr(b.owner, b.name) for b in boundaries]
    for boundary, original in zip(boundaries, originals, strict=True):
        setattr(boundary.owner, boundary.name, _stand_in(boundary, original, case))
    try:
        yield
    finally:
        for boundary, original in zip(boundaries, originals, strict=True):
            setattr(boundary.owner, boundary.name, original)


def _stand_in(
    boundary: Boundary, original: Callable[..., object], case: Case
) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        case.calls.append(Call(boundary, args, kwargs))
        if len(case.calls) - 1 == case.failed_at and case.failure is not None:
            return case.failure.act(*args, **kwargs)
        return boundary.answer(*args, **kwargs)

    if not inspect.iscoroutinefunction(original):
        return call

    async def call_async(*args: object, **kwargs: object) -> object:
        result = call(*args, **kwargs)
        return await result if inspect.isawaitable(result) else result

    return call_async
