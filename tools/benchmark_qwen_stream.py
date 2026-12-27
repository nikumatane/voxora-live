"""Compare Qwen ASR compute on identical Fast windows, without playback pacing."""

import argparse
import json
import time
import wave
from pathlib import Path

import numpy as np
from voxora_core.vad import SileroVAD

from voxora_live.qwen import _NAMES, QwenASR
from voxora_live.speech import phrases
from voxora_live.stream import speech_level


def stream(model, samples, language, chunk_ms):
    state = model.init_streaming(
        language=language, chunk_size_sec=chunk_ms / 1000, max_new_tokens=80
    )
    step = chunk_ms * 16
    for pos in range(0, len(samples), step):
        state = model.feed_audio(samples[pos : pos + step], state)
    return model.finish_streaming(state).text


def compare(
    model, windows, source, chunk_ms, include_source=False, clock=time.perf_counter
):
    language = _NAMES[source]
    for index, item in enumerate(windows, 1):
        # Full-window gain is shared, so this deliberately cannot measure live latency.
        pcm = speech_level(item.pcm)
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if index == 1:
            model.transcribe(samples, language=language)
            stream(model, samples, language, chunk_ms)

        start = clock()
        direct = model.transcribe(samples, language=language).text
        split = clock()
        streamed = stream(model, samples, language, chunk_ms)
        end = clock()
        row = {
            "index": index,
            "source": source,
            "offset_ms": item.offset_ms,
            "ready_ms": item.ready_ms,
            "chunk_ms": chunk_ms,
            "direct_compute_ms": (split - start) * 1000,
            "stream_compute_ms": (end - split) * 1000,
        }
        if include_source:
            row.update(direct_text=direct, stream_text=streamed)
        yield row


def main():
    from benchmark_live import RawWave

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=tuple(_NAMES), required=True)
    parser.add_argument("--asr", type=Path, required=True)
    parser.add_argument("--wav", type=Path, required=True, help="16 kHz mono PCM16 WAV")
    parser.add_argument("--chunk-ms", type=int, default=640)
    parser.add_argument("--include-source", action="store_true")
    args = parser.parse_args()
    if args.chunk_ms <= 0:
        parser.error("--chunk-ms must be positive")
    with wave.open(str(args.wav), "rb") as wav:
        windows = phrases(
            RawWave(wav), 45, SileroVAD(), overlap_ms=0, low_latency=True, adaptive=True
        )
        model = QwenASR(args.asr).engine
        for row in compare(
            model, windows, args.source, args.chunk_ms, args.include_source
        ):
            print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
