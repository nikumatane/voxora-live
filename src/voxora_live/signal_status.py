"""First-caption diagnostics. Observe PCM without retaining audio or changing VAD."""

from time import monotonic
from typing import BinaryIO

from .stream import _audible
from .timing import emit

WAIT_SECONDS = 12


class SignalStatus:
    def __init__(self, stream: BinaryIO, threshold: int):
        self.stream = stream
        self.threshold = threshold
        self.last_pcm = self.last_signal = self.last_loud = monotonic()
        self.loud_since = self.last_loud
        self.state = "listening"
        self.done = False

    def read(self, size: int) -> bytes:
        """Called by the existing capture thread, including short reads at EOF."""
        block = self.stream.read(size)
        if not self.done and block:
            now = monotonic()
            self.last_pcm = now
            if any(block):
                self.last_signal = now
                if len(block) % 2 == 0 and _audible(block, self.threshold):
                    if now - self.last_loud >= 2:
                        self.loud_since = now
                    self.last_loud = now
        return block

    def caption(self) -> None:
        self.done = True

    def tick(self) -> bool:
        """Called by the consumer while idle, even when the PCM pipe is blocked."""
        if self.done:
            return False
        now = monotonic()
        if now - self.last_pcm >= WAIT_SECONDS:
            state = "no_pcm"
        elif now - self.last_signal >= WAIT_SECONDS:
            state = "silent"
        elif now - self.last_loud >= WAIT_SECONDS:
            state = "quiet"
        elif now - self.loud_since >= WAIT_SECONDS and now - self.last_loud < 2:
            state = "audio"
        else:
            state = "listening"
        if state != self.state:
            self.state = state
            emit(event="signal", state=state)
        return True
