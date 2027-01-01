"""Reconnect at most one unfinished English phrase across a short pause."""

import re

from voxora_core import LiveRecognition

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


# The text-only path cannot recheck intonation. Respect a full stop even
# after a preposition ("I know what you're talking about.").
_AUX = re.compile(
    r"\b(?:i'm|you(?:'re|'ll)|we're|they're|he's|she's|it's)$", re.IGNORECASE
)
_INFINITIVE = re.compile(r"\bto [a-z]{3,}$")
_ANSWER = re.compile(r"(?:yes|no|okay|ok|yeah|nope|right|thanks)\b", re.IGNORECASE)


class CaptionRevision:
    """Reuse the prior source, never its translation or its audio."""

    def __init__(self):
        self.pending: tuple[int, int, str] | None = None
        self.joined = False

    def adjacent(self, item: Phrase) -> bool:
        if self.pending is None or item.voice_start_ms is None:
            return False
        _, end, _ = self.pending
        return 0 <= item.voice_start_ms - end <= 896

    def combine(self, item: Phrase, end: int, text: str) -> tuple[int, int, str] | None:
        """Evaluate a draft without consuming the previous caption."""
        if not self.adjacent(item) or _ANSWER.match(text) or text.endswith("?"):
            return None
        first, _, left = self.pending
        if end - first > 12_000:
            return None
        if (
            not _OPEN.search(left)
            and _INFINITIVE.search(left)
            and not re.match(r"(?:an?|the|my|your|our|their)\b", text, re.IGNORECASE)
        ):
            return None
        aux = _AUX.search(left)
        if aux and text.split()[0].casefold() == aux[0].casefold():
            text = text[len(aux[0]) :].lstrip()
        return (first, end, f"{left} {text}")

    def apply(self, item: Phrase, result: LiveRecognition) -> LiveRecognition:
        self.joined = False
        if result.language != "en" or not result.fragments:
            self.pending = None
            return result
        (start, end, text), *rest = result.fragments
        combined = self.combine(item, end, text)
        self.pending = None
        if combined:
            self.joined = True
            return LiveRecognition("en", (combined, *rest))

        # The single-line panel groups cues from one window. Replacing a
        # multi-cue panel would erase its other sentences. Never chain edits.
        if rest or item.reason not in ("pause", "len") or item.voice_end_ms is None:
            return result
        if text.endswith(".") and not text.endswith("..."):
            return result
        left = text.rstrip(".…").rstrip()
        if len(left.split()) >= 3 and (
            _OPEN.search(left)
            or _AUX.search(left)
            or (text.endswith(("...", "…")) and _INFINITIVE.search(left))
        ):
            self.pending = (start, item.voice_end_ms, left)
        return result
