"""Split one PCM stream on Silero speech boundaries, in the input sample clock."""

from collections import deque
from collections.abc import Callable, Iterator
from typing import BinaryIO, NamedTuple

from voxora_core.vad import SileroVAD

from .stream import BYTES_PER_MS, _audible, segments, speech_level

STEP_MS = 32
STEP_BYTES = STEP_MS * BYTES_PER_MS
MAX_STEPS = 5000 // STEP_MS
PRE_STEPS = 10
DEFAULT_OVERLAP_MS = 960


class Phrase(NamedTuple):
    offset_ms: int
    pcm: bytes
    ready_ms: int
    voice_end_ms: int
    reason: str


def _frames(stream: BinaryIO) -> Iterator[bytes]:
    # Pipe reads can be short. Only the detector receives right padding at EOF.
    pending = bytearray()
    while block := stream.read(STEP_BYTES - len(pending)):
        pending.extend(block)
        if len(pending) == STEP_BYTES:
            yield bytes(pending)
            pending.clear()
    if len(pending) % 2:
        raise ValueError("Truncated PCM input: expected whole 16-bit samples")
    if pending:
        yield bytes(pending)


def phrases(
    stream: BinaryIO,
    threshold: int,
    detect: Callable[[bytes], float],
    *,
    overlap_ms: int = DEFAULT_OVERLAP_MS,
    low_latency: bool = False,
) -> Iterator[Phrase]:
    """Keep speech-gated pre-roll and recycle audio only at forced boundaries."""
    pre = deque(maxlen=PRE_STEPS)
    frames = []
    tail = b""
    position = 0
    quiet = voiced = steps = 0
    speaking = False
    last_voice = 0
    continuation = False
    for block in _frames(stream):
        position += len(block)
        prob = detect(block.ljust(STEP_BYTES, b"\0"))
        speaking = prob >= (0.35 if speaking else 0.5)
        if not frames:
            if not speaking or not _audible(block, threshold):
                if len(pre) == PRE_STEPS:
                    continuation = False
                    tail = b""
                pre.append(block)
                continue
            frames.extend(pre)
            pre.clear()
        frames.append(block)
        steps += 1
        if speaking:
            last_voice = position // BYTES_PER_MS
            voiced += 1
            quiet = 0
        else:
            quiet += 1
        # Short replies benefit from context. Long utterances can end on a
        # shorter pause, before the time budget runs out.
        span_ms = (steps - quiet) * STEP_MS
        if low_latency and span_ms >= 2000:
            # Use a brief gap in continuous dialogue. Keep more context for
            # short replies and residual speech following a forced cut.
            pause = 3
        elif not continuation and span_ms < 2000:
            pause = 14 if low_latency else 20
        elif span_ms < 3500:
            pause = 8
        else:
            pause = 5
        if quiet < pause and steps < MAX_STEPS:
            continue
        reason = "pause" if quiet >= pause else "len"
        # Even after a forced split, a few residual frames can cause Whisper
        # to rephrase the reused tail as a new sentence.
        if voiced >= 3:
            pcm = tail + b"".join(frames)
            yield Phrase(
                (position - len(pcm)) // BYTES_PER_MS,
                pcm,
                position // BYTES_PER_MS,
                last_voice,
                reason,
            )
        continuation = reason == "len" and voiced >= 3
        if continuation and overlap_ms:
            tail = pcm[-overlap_ms * BYTES_PER_MS :]
        else:
            tail = b""
        frames.clear()
        steps = quiet = voiced = 0
    if voiced >= 3:
        pcm = tail + b"".join(frames)
        yield Phrase(
            (position - len(pcm)) // BYTES_PER_MS,
            pcm,
            position // BYTES_PER_MS,
            last_voice,
            "eof",
        )


def split(stream, threshold, vad, overlap_ms, *, low_latency=False):
    if vad == "rms":
        return segments(stream, threshold)
    return phrases(
        stream, threshold, SileroVAD(), overlap_ms=overlap_ms, low_latency=low_latency
    )


def transcribe(session, source):
    """Compute shared audio after queue drops, using only consumed windows."""
    previous_end = 0
    for item in source:
        offset, pcm = item[:2]
        overlap = max(0, previous_end - offset)
        if isinstance(item, Phrase):
            cues = session.transcribe_pcm(
                speech_level(pcm), offset, live=True, overlap_ms=overlap
            )
        else:
            cues = session.transcribe_pcm(speech_level(pcm), offset)
        previous_end = offset + len(pcm) // BYTES_PER_MS
        yield item, overlap, cues
