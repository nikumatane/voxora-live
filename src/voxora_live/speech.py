"""Split one PCM stream on Silero speech boundaries, in the input sample clock."""

from collections import deque
from collections.abc import Callable, Iterator
from time import monotonic_ns
from typing import BinaryIO, NamedTuple

from voxora_core import LiveRecognition
from voxora_core.segmentation import merge_fragments
from voxora_core.vad import SileroVAD

from .stream import BYTES_PER_MS, _audible, segments, speech_level
from .timing import BatchTiming

STEP_MS = 32
STEP_BYTES = STEP_MS * BYTES_PER_MS
MAX_STEPS = 5000 // STEP_MS
LONG_STEPS = 6400 // STEP_MS
PREVIEW_STEPS = 66  # 2.112 s of speech, excluding pauses and pre-roll
EXTENDED_STEPS = 7680 // STEP_MS
PRE_STEPS = 10
DEFAULT_OVERLAP_MS = 960
REVIEW_IDLE_MS = 6000


class Phrase(NamedTuple):
    offset_ms: int
    pcm: bytes
    ready_ms: int
    voice_end_ms: int | None
    reason: str
    timing: BatchTiming | None = None
    voice_start_ms: int | None = None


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
    timed: bool = False,
    preview: str = "off",
    adaptive: bool = False,
    conversational: bool = False,
    draft: bool = False,
    agreement: bool = False,
    dynamic: bool = False,
    confirmed: bool = False,
    longer: bool = False,
    flush_idle: bool = False,
    long_preview: bool = False,
    early_preview: bool = False,
) -> Iterator[Phrase]:
    """Keep speech-gated pre-roll and recycle audio only at forced boundaries.

    Conversational mode protects brief mid-sentence pauses and overlaps more
    of the remaining silence with a guarded recognition when enabled.
    """
    if preview not in ("off", "guard", "broad"):
        raise ValueError("invalid preview policy")
    if adaptive and not low_latency:
        raise ValueError("adaptive pauses require low latency splitting")
    if conversational and not adaptive:
        raise ValueError("conversational pauses require adaptive splitting")
    draft_steps = (34, 56) if conversational else (40, 66)
    max_steps = LONG_STEPS if longer else MAX_STEPS
    extended = guarded = False
    pre = deque(maxlen=PRE_STEPS)
    frames = []
    tail = b""
    position = 0
    quiet = voiced = steps = 0
    speaking = False
    last_voice = 0
    continuation = False
    voice_ns = vad_ns = 0
    onset = None
    for block in _frames(stream):
        received = monotonic_ns() if timed else 0
        position += len(block)
        prob = detect(block.ljust(STEP_BYTES, b"\0"))
        cost = monotonic_ns() - received if timed else 0
        speaking = prob >= (0.35 if speaking else 0.5)
        if not frames:
            if not speaking or not _audible(block, threshold):
                if len(pre) == PRE_STEPS:
                    continuation = False
                    tail = b""
                if (
                    flush_idle
                    and last_voice
                    and position // BYTES_PER_MS - last_voice >= REVIEW_IDLE_MS
                ):
                    yield Phrase(
                        position // BYTES_PER_MS,
                        b"",
                        position // BYTES_PER_MS,
                        None,
                        "idle",
                    )
                    last_voice = 0
                pre.append(block)
                continue
            frames.extend(pre)
            pre.clear()
            # Inter-phrase silence excludes pre-roll and recycled audio, even
            # when the user turns off wall-clock performance measurements.
            onset = (position - len(block)) // BYTES_PER_MS
        vad_ns += cost
        frames.append(block)
        steps += 1
        if speaking:
            voice_ns = received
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
        if conversational:
            # Finish short answers sooner. Near the hard cap, holding a
            # natural pause can instead force a cut in the next word.
            if span_ms >= 3000:
                pause = 3 if prob <= 0.12 else 6
            elif span_ms >= 2000:
                pause = 7 if prob <= 0.12 else 8
            elif not continuation and prob <= 0.08:
                pause = 11
        elif adaptive:
            # A weak dip in speech probability often occurs mid-word. A very
            # clear pause after a short reply can be confirmed sooner.
            if span_ms >= 2000 and prob > 0.12:
                pause = 6
            elif 1000 <= span_ms < 2000 and prob <= 0.08:
                pause = min(pause, 10)
        # A rising speech probability during a short dip often marks a
        # consonant rather than a boundary. On sustained speech, let a
        # clear dip end the phrase before the hard limit cuts a word.
        if long_preview and not continuation and span_ms >= 3000:
            pause = 3 if span_ms >= 4500 else 5
            if prob > 0.18:
                pause += 2
        if longer:
            pause = max(pause, 11 if span_ms < 2500 else 7)
        if quiet < pause and steps < (EXTENDED_STEPS if extended else max_steps):
            # Decode one prefix after 1.6 s of actual speech. Never feed a
            # prefix to the overlap history, or back into the detector.
            prefix = draft and speaking and voiced == 50 and span_ms <= 3500
            # Let an uninterrupted speaker finish after the old hard cut.
            # Only extend a window with a provisional display, never an
            # overlapping continuation which needs word-level deduplication.
            extra = None
            if long_preview and not continuation and speaking:
                if early_preview and voiced == 41:
                    # Probe without changing pause, overlap or the hard limit.
                    extra = "early"
                elif early_preview and voiced in (92, 152) and not guarded:
                    # Bound the extra work to two probes in sustained speech.
                    extra = "grow" if voiced == 92 else "refine"
                elif voiced == PREVIEW_STEPS:
                    prefix = extended = True
                elif voiced == 112:
                    # Give a withheld prefix one more chance on long speech.
                    prefix = True
                elif voiced == 128 and not guarded:
                    # Only uninterrupted speech gets an optional extension.
                    # The consumer skips it unless the first draft can grow.
                    extra = "extend"
            probe = agreement and draft and speaking and voiced == 28
            if confirmed:
                # Earlier, stricter trials. Count only speech, not pre-roll or gaps.
                probe = speaking and voiced == 17
                prefix = speaking and voiced in (30, 49) and span_ms <= 3500
            elif dynamic:
                # A third look is consumed only if earlier translations disagreed.
                probe = speaking and voiced == 24
                prefix = speaking and voiced in draft_steps and span_ms <= 3500
            # Begin speculative recognition during silence. A resumed
            # voice invalidates the proposal before it can be committed.
            guard_steps = 5
            if conversational:
                guard_steps = 2 if span_ms >= 2000 else 3
            # Use the first dip near an ordinary sentence end for one
            # tentative decode. Keep listening until the normal VAD boundary.
            early = (
                long_preview
                and not guarded
                and not continuation
                and 2000 <= span_ms < 4500
                and quiet == 2
            )
            guarded |= early
            if (
                early
                or prefix
                or extra
                or probe
                or (
                    voiced >= 3
                    and (
                        (preview == "guard" and quiet == guard_steps and not tail)
                        or (preview == "broad" and quiet == 2)
                    )
                )
            ):
                trial = tail + b"".join(frames)
                reason = "probe" if probe else "draft" if prefix else "preview"
                yield Phrase(
                    (position - len(trial)) // BYTES_PER_MS,
                    trial,
                    position // BYTES_PER_MS,
                    last_voice,
                    extra or reason,
                    voice_start_ms=onset,
                )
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
                BatchTiming(voice_ns, vad_ns / 1e6) if timed else None,
                onset,
            )
        continuation = reason == "len" and voiced >= 3
        if continuation and overlap_ms:
            tail = pcm[-overlap_ms * BYTES_PER_MS :]
        else:
            tail = b""
        frames.clear()
        extended = guarded = False
        steps = quiet = voiced = vad_ns = 0
    if voiced >= 3:
        pcm = tail + b"".join(frames)
        yield Phrase(
            (position - len(pcm)) // BYTES_PER_MS,
            pcm,
            position // BYTES_PER_MS,
            last_voice,
            "eof",
            BatchTiming(voice_ns, vad_ns / 1e6) if timed else None,
            onset,
        )


def split(
    stream,
    threshold,
    vad,
    overlap_ms,
    *,
    low_latency=False,
    timed=False,
    conversational=False,
    long_preview=False,
    early_preview=False,
):
    if vad == "rms":
        source = segments(stream, threshold)
        if not timed:
            return source
        # The RMS splitter has no timestamp for the last voiced frame.
        return (
            Phrase(
                offset,
                pcm,
                offset + len(pcm) // BYTES_PER_MS,
                None,
                "rms",
                BatchTiming(None, None),
            )
            for offset, pcm in source
        )
    return phrases(
        stream,
        threshold,
        SileroVAD(),
        overlap_ms=overlap_ms,
        low_latency=low_latency,
        timed=timed,
        adaptive=conversational,
        conversational=conversational,
        long_preview=long_preview,
        early_preview=early_preview,
    )


def transcribe(session, source, *, revision=None, preview=None):
    """Compute shared audio after queue drops, using only consumed windows."""
    previous_end = 0
    proposal = None
    for item in source:
        offset, pcm = item[:2]
        overlap = max(0, previous_end - offset)
        if isinstance(item, Phrase) and item.reason == "preview":
            begin = monotonic_ns()
            result = session.recognize_live(speech_level(pcm), offset)
            proposal = (
                offset,
                item.voice_end_ms,
                result,
                (monotonic_ns() - begin) / 1e6,
            )
            continue
        options = {}
        if isinstance(item, Phrase) and item.reason != "rms":
            options.update(live=True, overlap_ms=overlap)
            if (
                item.voice_start_ms is not None
                and item.ready_ms - item.voice_start_ms > MAX_STEPS * STEP_MS
            ):
                options["smart"] = True
        timing = item.timing if isinstance(item, Phrase) else None
        if timing:
            timing.start_ns = monotonic_ns()
            options["timing"] = timing.inference
        candidate = None
        if proposal and proposal[0] == offset:
            _, end, recognition, cost = proposal
            # Any resumed speech invalidates the proposal. Only a normal
            # pause with the very same last voiced frame may commit it.
            if (
                item.reason == "pause"
                and not overlap
                and end == item.voice_end_ms
                and recognition.fragments
            ):
                candidate = recognition
            if timing:
                timing.guard_ms = cost
                timing.reused = candidate is not None
        proposal = None
        if candidate is None:
            normalized = speech_level(pcm)
            if timing:
                timing.inference.prep_ms = (monotonic_ns() - timing.start_ns) / 1e6
            if revision is not None:
                candidate = session.recognize_live(
                    normalized, offset, overlap_ms=overlap, timing=options.get("timing")
                )
        if candidate is None:
            cues = session.transcribe_pcm(normalized, offset, **options)
        else:
            if revision is not None:
                if options.get("smart") or overlap:
                    lang = candidate.language
                    if lang != session.target:
                        candidate = LiveRecognition(
                            lang, tuple(merge_fragments(candidate.fragments, lang))
                        )
                candidate = revision.apply(item, candidate)
            update = preview.final_callback(candidate) if preview else None
            cues = session.commit_live(
                candidate,
                timing=options.get("timing"),
                **({"on_update": update} if update else {}),
            )
        previous_end = offset + len(pcm) // BYTES_PER_MS
        yield item, overlap, cues
