"""Frame a 16 kHz mono PCM stream without losing its original time reference."""

import sys
from array import array
from collections import deque
from collections.abc import Iterator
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


def segments(stream: BinaryIO, threshold: int) -> Iterator[tuple[int, bytes]]:
    """Yield (start_ms, samples) on silence or after five seconds."""
    pre_roll = deque(maxlen=160 // FRAME_MS)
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
            frames.extend(pre_roll)
            pre_roll.clear()
        frames.append(frame)
        silence = 0 if loud else silence + 1
        if silence >= QUIET_FRAMES or len(frames) == MAX_FRAMES:
            pcm = b"".join(frames)
            yield (position - len(pcm)) // BYTES_PER_MS, pcm
            frames.clear()
    if frames:
        pcm = b"".join(frames)
        yield (position - len(pcm)) // BYTES_PER_MS, pcm


def latest(source: Iterator[tuple[int, bytes]]) -> Iterator[tuple[int, bytes]]:
    """Drain a live source in parallel and keep at most two pending phrases."""
    queue = deque()
    ready = Condition()

    def collect():
        try:
            for phrase in source:
                with ready:
                    if len(queue) == 2:
                        discarded, _ = queue.popleft()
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
            ready.wait_for(lambda: queue)
            item = queue.popleft()
        if item is None:
            break
        if isinstance(item, Exception):
            raise item
        yield item
