"""Feed a complete WAV to one stateful Voxtral Realtime session without VAD resets."""

import argparse
import json
import time
import wave
from pathlib import Path


def frames(model, pcm, step_ms, synchronize):
    """Return audio arrival time, cumulative ASR text and final status."""
    import numpy as np

    session = model.create_streaming_session(
        temperature=0.0, transcription_delay_ms=480
    )
    if session.input_sample_rate != 16000:
        raise ValueError("expected a 16 kHz streaming model")
    size = step_ms * 32
    text = ""
    for start in range(0, len(pcm), size):
        chunk = pcm[start : start + size]
        session.feed(np.frombuffer(chunk, dtype="<i2").astype(np.float32) / 32768)
        text += "".join(session.step(max_decode_tokens=16))
        synchronize()
        yield (start + len(chunk)) / 32, text.strip(), False
        if session.done and start + size < len(pcm):
            raise RuntimeError("recognition finished before the audio stream")
    session.close()
    while not session.done:
        text += "".join(session.step(max_decode_tokens=16))
    synchronize()
    yield len(pcm) / 32, text.strip(), True


def measure(events, include_text=False, clock=time.monotonic):
    """Simulate one serial recognizer fed at media time, including empty steps."""
    previous = clock()
    total = 0.0
    final = False
    wall = 0
    first = None
    for ready, text, final in events:
        now = clock()
        compute = (now - previous) * 1000
        total += compute
        wall = max(ready, wall) + compute
        if first is None and sum(c.isalnum() for c in text) >= 2:
            first = wall
        if include_text:
            print(
                json.dumps(
                    {
                        "audio_ms": ready,
                        "available_ms": wall,
                        "text": text,
                        "final": final,
                    },
                    ensure_ascii=False,
                )
            )
        previous = clock()
    if not final or not ready:
        raise RuntimeError("missing audio or end of stream")
    return {
        "duration_ms": ready,
        "rtf": total / ready,
        "first_ms": first,
        "flush_delay_ms": wall - ready,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, nargs="+")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--step-ms", type=int, choices=(80, 160, 320, 640), default=320)
    parser.add_argument("--include-text", action="store_true")
    args = parser.parse_args()
    if not (args.model / "config.json").is_file():
        parser.error("expected a local Voxtral Realtime directory")
    import mlx.core as mx
    from benchmark_live import RawWave, rss_mib
    from mlx_audio.stt import load

    model = load(args.model.resolve(), strict=True)
    mx.synchronize()
    for trial, path in enumerate(args.wav, 1):
        with wave.open(str(path), "rb") as f:
            pcm = RawWave(f).read(f.getnframes() * 2)
        if not pcm:
            parser.error("empty audio")
        if trial == 1:
            list(frames(model, pcm[:96000], args.step_ms, mx.synchronize))
        row = measure(
            frames(model, pcm, args.step_ms, mx.synchronize), args.include_text
        )
        row["peak_rss_mib"] = rss_mib()
        row["trial"] = trial
        row["mlx_peak_mib"] = mx.get_peak_memory() / 1048576
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
