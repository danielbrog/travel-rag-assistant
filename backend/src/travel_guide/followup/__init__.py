"""Which chunks a question gets, given the earlier questions of the chat (ADR 0016).

A strategy turns the question, the earlier questions and Claude's last suggested question into
the chunks sent to Claude, using a search function that already has its connection and filters.
One strategy exists today; a second can sit beside it for an A/B comparison later.
"""

from collections.abc import Callable, Sequence
from typing import Protocol

from travel_guide.retrieve import Hit

SearchFn = Callable[[str, int], list[Hit]]  # (text, k) -> best chunks first


class Strategy(Protocol):
    def retrieve(
        self, search: SearchFn, question: str, earlier: Sequence[str], suggestion: str | None
    ) -> list[Hit]: ...


def get_strategy() -> Strategy:
    from travel_guide.followup.concat import ConcatRoundRobin

    return ConcatRoundRobin()
