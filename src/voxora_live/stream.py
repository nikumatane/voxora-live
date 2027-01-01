"""Frame a 16 kHz mono PCM stream without losing its original time reference."""

import sys
from array import array
from collections import deque
from collections.abc import Callable, Iterator
from threading import Condition, Thread
from typing import BinaryIO

FRAME_MS = 20
BYTES_PER_MS = 32
FRAME_BYTES = FRAME_MS * BYTES_PER_MS
MAX_FRAMES = 5000 // FRAME_MS
QUIET_FRAMES = 400 // FRAME_MS


def _audible(frame: bytes, threshold: int) -> bool:
    samples = array("h", frame)
    if sys.byteorder != "little":
        samples.byteswap()
    return sum(x * x for x in samples) >= len(samples) * threshold**2


def speech_level(pcm: bytes) -> bytes:
    """Raise very quiet utterances before ASR, never before the silence gate."""
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2")
    peak = max(int(samples.max()), -int(samples.min()))
    if not peak or peak >= 8192:
        return pcm
    gain = min(12.0, 8192 / peak)
    return (samples * gain).astype("<i2").tobytes()


def segments(stream: BinaryIO, threshold: int) -> Iterator[tuple[int, bytes]]:
    """Keep weak initial syllables without reducing the five-second speech budget."""
    pre_roll = deque(maxlen=QUIET_FRAMES)
    frames = []
    silence = 0
    position = 0
    while frame := stream.read(FRAME_BYTES):
        if len(frame) % 2:
            raise ValueError("Truncated PCM input: expected whole 16-bit samples")
        position += len(frame)
        loud = _audible(frame, threshold)
        if not frames:
            if not loud:
                pre_roll.append(frame)
                continue
            leading = len(pre_roll)
            frames.extend(pre_roll)
            pre_roll.clear()
        frames.append(frame)
        silence = 0 if loud else silence + 1
        if silence >= QUIET_FRAMES or len(frames) - leading >= MAX_FRAMES:
            pcm = b"".join(frames)
            yield (position - len(pcm)) // BYTES_PER_MS, pcm
            frames.clear()
    if frames:
        pcm = b"".join(frames)
        yield (position - len(pcm)) // BYTES_PER_MS, pcm


def latest[T: tuple](
    source: Iterator[T],
    *,
    on_drop: Callable[[], None] | None = None,
    speculative: Callable[[T], bool] | None = None,
    on_idle: Callable[[], bool] | None = None,
) -> Iterator[T]:
    """Keep at most two pending phrases. Return False from on_idle to stop polling."""
    queue = deque()
    ready = Condition()

    def collect():
        try:
            for phrase in source:
                with ready:
                    if speculative and queue:
                        # Keep only the newest speculative input. A pending
                        # final takes priority over any speculative update.
                        if speculative(queue[-1]):
                            queue.pop()
                        elif speculative(phrase):
                            continue
                    if len(queue) == 2:
                        discarded = queue.popleft()[0]
                        if on_drop:
                            on_drop()
                        print(
                            f"voxora-live: skipping backlog at {discarded} ms",
                            file=sys.stderr,
                        )
                    queue.append(phrase)
                    ready.notify()
        except Exception as error:  # noqa: BLE001 - re-raised in the consumer thread
            result = error
        else:
            result = None
        with ready:
            queue.append(result)
            ready.notify()

    Thread(target=collect, daemon=True).start()
    while True:
        with ready:
            available = ready.wait_for(
                lambda: bool(queue), timeout=1 if on_idle else None
            )
            if available:
                item = queue.popleft()
        if not available:
            # Keep the capture thread free to append even while reporting status.
            if on_idle and not on_idle():
                on_idle = None
            continue
        if item is None:
            break
        if isinstance(item, Exception):
            raise item
        yield item
