"""Replay a 16 kHz mono PCM WAV in real time. No microphone or system audio."""

import argparse
import json
import statistics
import sys
import time
import wave

from voxora_core.cli import add_model_args, build_pipeline

from voxora_live.stream import (
    BYTES_PER_MS,
    FRAME_BYTES,
    _audible,
    latest,
    segments,
    speech_level,
)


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


def measure(session, reader, threshold):
    delays = []
    for offset, pcm in latest(segments(reader, threshold)):
        start = time.monotonic()
        cues = list(session.transcribe_pcm(speech_level(pcm), offset))
        now = time.monotonic()
        end = offset + voice_end(pcm, threshold)
        delay = round((now - reader.start) * 1000) - end
        if cues:
            delays.append(delay)
        print(
            json.dumps(
                {
                    "offset_ms": offset,
                    "voice_end_ms": end,
                    "compute_ms": round((now - start) * 1000),
                    "delay_ms": delay if cues else None,
                    "cues": len(cues),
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
    parser.add_argument("--threshold", type=int, default=180)
    add_model_args(parser)
    args = parser.parse_args()
    if not 1 <= args.threshold <= 32767:
        parser.error("invalid silence threshold")
    try:
        with wave.open(args.wav, "rb") as wav:
            session = build_pipeline(args)
            measure(session, PacedWave(wav), args.threshold)
    except (OSError, RuntimeError, ValueError, wave.Error) as exc:
        parser.exit(1, f"replay: {exc}\n")


if __name__ == "__main__":
    main()
