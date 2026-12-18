"""Replay a 16 kHz mono PCM WAV in real time. No microphone or system audio."""

import argparse
import json
import statistics
import sys
import time
import wave

from voxora_live.cli import build_session, parse_options
from voxora_live.speech import DEFAULT_OVERLAP_MS, Phrase, split, transcribe
from voxora_live.stream import (
    BYTES_PER_MS,
    FRAME_BYTES,
    _audible,
    latest,
)
from voxora_live.timing import Monitor, emit


class PacedWave:
    def __init__(self, wav):
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (
            1,
            2,
            16000,
        ):
            raise ValueError("expected 16 kHz mono PCM16 WAV")
        self.wav = wav
        self.start = time.monotonic()

    def read(self, size):
        data = self.wav.readframes(size // 2)
        deadline = self.start + self.wav.tell() / 16000
        time.sleep(max(0, deadline - time.monotonic()))
        return data


def voice_end(pcm, threshold):
    """End of last above-threshold frame in ms, excluding trailing silence."""
    for pos in reversed(range(0, len(pcm), FRAME_BYTES)):
        if _audible(pcm[pos : pos + FRAME_BYTES], threshold):
            return min(pos + FRAME_BYTES, len(pcm)) // BYTES_PER_MS
    raise ValueError("expected an audible phrase")


def measure(
    session,
    reader,
    threshold,
    vad="silero",
    overlap_ms=DEFAULT_OVERLAP_MS,
    *,
    low_latency=False,
    timed=False,
):
    delays = []
    monitor = Monitor() if timed else None
    init = time.monotonic_ns()
    source = split(
        reader, threshold, vad, overlap_ms, low_latency=low_latency, timed=timed
    )
    if timed:
        emit(event="splitter", vad_load_ms=(time.monotonic_ns() - init) / 1e6)
    queued = latest(source, on_drop=monitor.drop if monitor else None)
    for index, (item, shared, pending) in enumerate(transcribe(session, queued), 1):
        offset, pcm = item[:2]
        start = time.monotonic()
        count = 0
        for _ in pending:
            count += 1
            if timed and count == 1:
                item.timing.first_ns = time.monotonic_ns()
        now = time.monotonic()
        record = (
            item.timing.record(item, shared, index, count, monitor.dropped)
            if timed
            else {}
        )
        end = (
            item.voice_end_ms
            if isinstance(item, Phrase) and item.voice_end_ms is not None
            else offset + voice_end(pcm, threshold)
        )
        delay = round((now - reader.start) * 1000) - end
        if count:
            delays.append(delay)
        print(
            json.dumps(
                {
                    **record,
                    "offset_ms": offset,
                    "reason": item.reason if isinstance(item, Phrase) else "rms",
                    "overlap_ms": shared,
                    "voice_end_ms": end,
                    "compute_ms": round((now - start) * 1000),
                    "delay_ms": delay if count else None,
                    "cues": count,
                }
            ),
            flush=True,
        )
    if not delays:
        raise ValueError("no subtitles generated")
    print(
        f"{len(delays)} translated phrases, median {statistics.median(delays):g} ms, max {max(delays)} ms",
        file=sys.stderr,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav")
    args = parse_options(parser)
    try:
        with wave.open(args.wav, "rb") as wav:
            start = time.monotonic_ns()
            session = build_session(args)
            if not args.no_metrics:
                emit(event="startup", model_load_ms=(time.monotonic_ns() - start) / 1e6)
            measure(
                session,
                PacedWave(wav),
                args.threshold,
                args.vad,
                args.overlap_ms,
                low_latency=args.low_latency,
                timed=not args.no_metrics,
            )
    except (OSError, RuntimeError, ValueError, wave.Error) as exc:
        parser.exit(1, f"replay: {exc}\n")


if __name__ == "__main__":
    main()
