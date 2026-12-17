"""The default strategy: the question alone, then joined to each earlier question (ADR 0016).

"what about in winter?" alone finds winter anywhere; "tell me about banff what about in winter?"
finds Banff in winter. Each earlier question gets its own search, so "go back to the first one"
can still reach the first topic, and the question alone keeps its own share (and the first pick),
so a question that stands on its own or changes the subject isn't dragged back to the old topic.
Shares are taken in turns rather than merged by rank fusion, which pushed up loosely matching
chunks that two searches happened to share.
"""

from collections.abc import Sequence

from travel_guide.followup import SearchFn
from travel_guide.retrieve import MAX_QUESTION_CHARS, Hit

FIRST_CHUNKS = 8  # a first question: what the retrieval eval scored
FOLLOWUP_CHUNKS = 12  # 2-5 searches: 6, 4, 3 or (with a suggestion and 3 earlier) 2-3 each
EARLIER_CHARS = 300  # an earlier question is cut to this, or shorter so the new one fits whole


def search_texts(question: str, earlier: Sequence[str], suggestion: str | None) -> list[str]:
    """The texts to search, in picking order: the question alone, then joined to the suggestion,
    then to each earlier question, newest first. Each fits retrieve()'s length limit."""
    # What each earlier text may take in its search: 300, or less so the question fits whole.
    leading_room = min(EARLIER_CHARS, MAX_QUESTION_CHARS - len(question) - 1)
    leading_contexts = [
        t[: max(leading_room, 0)].strip() for t in [suggestion or "", *reversed(earlier)]
    ]
    search_queries = [question] + [f"{lead} {question}" for lead in leading_contexts if lead]
    return list(dict.fromkeys(search_queries))  # a repeated question or "yes" is searched once


def merge(lists: Sequence[Sequence[Hit]], total: int) -> list[Hit]:
    """Equal shares taken in turns, best first, each chunk once. Slots a short list can't fill
    go to the others, still in turns."""
    if not lists:
        return []
    shares = [total // len(lists) + (i < total % len(lists)) for i in range(len(lists))]
    taken: dict[str, Hit] = {}
    counts = [0] * len(lists)
    pos = [0] * len(lists)

    def take(i: int) -> bool:
        while pos[i] < len(lists[i]):
            hit = lists[i][pos[i]]
            pos[i] += 1
            if hit.chunk_key not in taken:
                taken[hit.chunk_key] = hit
                counts[i] += 1
                return True
        return False

    for limits in (shares, [total] * len(lists)):  # the shares first, then any spare slots
        progress = True
        while progress and len(taken) < total:
            progress = False
            for i in range(len(lists)):
                if len(taken) < total and counts[i] < limits[i] and take(i):
                    progress = True
    return list(taken.values())


class ConcatRoundRobin:
    """The question alone, plus one search per earlier question (and suggestion) joined to it."""

    def retrieve(
        self, search: SearchFn, question: str, earlier: Sequence[str], suggestion: str | None
    ) -> list[Hit]:
        texts = search_texts(question, earlier, suggestion)
        if texts == [question]:  # a first question: no earlier question and no suggestion
            return search(question, FIRST_CHUNKS)
        return merge([search(text, FOLLOWUP_CHUNKS) for text in texts], FOLLOWUP_CHUNKS)
