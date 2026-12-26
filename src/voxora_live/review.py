"""Collect contiguous audio for non-overlapping corrections on the capture thread."""

from dataclasses import dataclass

from .speech import LONG_STEPS, PRE_STEPS, REVIEW_IDLE_MS, STEP_MS
from .stream import BYTES_PER_MS


@dataclass(frozen=True)
class ReviewBlock:
    first: int
    last: int
    start_ms: int
    end_ms: int
    pcm: bytes
    reason = "review"


class ReviewAudio:
    """Only retain input from the current group and one final speech window."""

    def __init__(self, reader, minimum_ms: int):
        self.reader = reader
        self.minimum = minimum_ms
        self.audio = bytearray()
        self.cursor = 0

    def read(self, size):
        block = self.reader.read(size)
        self.cursor += len(block)
        self.audio.extend(block)
        # A reply can start just before the idle flush and run to a forced cut.
        final_window = (LONG_STEPS + PRE_STEPS) * STEP_MS
        limit = (self.minimum + REVIEW_IDLE_MS + final_window) * BYTES_PER_MS
        if len(self.audio) > limit + 32000:
            del self.audio[:-limit]
        return block

    def attach(self, events):
        """Insert each review job after its last foreground window, never a probe."""
        pending = None
        last = end = 0
        for event in events:
            if event.reason == "idle":
                if pending:
                    yield pending
                    pending = None
                continue
            yield event
            if event.reason in ("preview", "probe", "draft"):
                continue
            base = self.cursor - len(self.audio)
            if pending and pending.start_ms * BYTES_PER_MS < base:
                yield pending
                pending = None
            first = pending.first if pending else last + 1
            start = pending.start_ms if pending else max(end, event.offset_ms)
            last += 1
            end = event.ready_ms
            left = start * BYTES_PER_MS - base
            right = end * BYTES_PER_MS - base
            if left < 0 or right > len(self.audio):
                raise RuntimeError("review audio no longer available")
            pending = ReviewBlock(
                first, last, start, end, bytes(self.audio[left:right])
            )
            if end - start >= self.minimum:
                yield pending
                pending = None
        if pending:
            yield pending
