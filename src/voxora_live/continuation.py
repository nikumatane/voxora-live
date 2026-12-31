"""Bounded audio look-back for unfinished English phrases in non-overlapping ASR."""

import re

from .speech import Phrase
from .stream import BYTES_PER_MS

# A short break can sound like a period to a windowed recognizer. Restrict
# retries to open constituents, including a possible split inside a number.
_OPEN = re.compile(
    r"\b(?:a|an|the|my|your|our|their|its|of|about|for|from|into|to|with|"
    r"because|and|but|or|by|(?:by|of|for) [a-z]+ing|"
    r"began|started|starting)\.?$",
    re.IGNORECASE,
)

# A pause before a multiplier can follow a whole number ("fifteen
# thousand") or part of a word. Avoid joining the end of a spoken year.
_QUANTITY = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|[0-9]{1,3})\.?$",
    re.IGNORECASE,
)


def unfinished(text: str) -> bool:
    text = text.strip()
    words = text.split()
    if len(words) < 3:
        return False
    if _OPEN.search(text):
        return True
    return bool(_QUANTITY.search(text)) and words[-2].lower() not in {
        "hundred",
        "thousand",
        "nineteen",
        "twenty",
    }


def extend(previous: Phrase | None, item: Phrase) -> tuple[int, bytes]:
    """Join at most one adjacent window, preserving the silence on the PCM clock."""
    if (
        previous
        and previous.voice_end_ms is not None
        and item.voice_start_ms is not None
    ):
        gap = item.voice_start_ms - previous.voice_end_ms
        pad = item.offset_ms - previous.ready_ms
        if previous.reason == "pause" and 0 <= gap <= 512 and 0 <= pad <= 512:
            return previous.offset_ms, (
                previous.pcm + bytes(pad * BYTES_PER_MS) + item.pcm
            )
    return item.offset_ms, item.pcm
