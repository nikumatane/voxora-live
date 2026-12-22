"""Benchmark one local speech engine per process, separately from the desktop app."""

import argparse
import json
import queue
import statistics
import sys
import threading
import time
import unicodedata
import wave
from contextlib import ExitStack
from pathlib import Path

from voxora_core import Pipeline
from voxora_core.vad import SileroVAD

from voxora_live.replay import PacedWave
from voxora_live.speech import phrases
from voxora_live.stream import speech_level


def rss_mib():
    if sys.platform not in ("darwin", "linux"):
        return None
    import resource

    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value / (1048576 if sys.platform == "darwin" else 1024), 1)


def cer(reference, text):
    """Levenshtein on NFKC letters and numbers in reading order."""

    def normalize(s):
        return "".join(c for c in unicodedata.normalize("NFKC", s) if c.isalnum())

    ref, hyp = normalize(reference), normalize(text)
    if not ref:
        raise ValueError("reference has no letters or digits")
    costs = list(range(len(hyp) + 1))
    for i, x in enumerate(ref, 1):
        row = [i]
        for j, y in enumerate(hyp, 1):
            row.append(min(row[-1] + 1, costs[j] + 1, costs[j - 1] + (x != y)))
        costs = row
    return round(100 * costs[-1] / len(ref), 2)


class Faster:
    def __init__(self, path, device, search):
        from faster_whisper import WhisperModel

        self.model = WhisperModel(
            str(path),
            device=device,
            local_files_only=True,
            compute_type="int8" if device == "cpu" else "float16",
        )
        self.search = search

    def transcribe(self, samples, **kwargs):
        # Core requests word alignment only at an overlap boundary in Live.
        if self.search == "greedy" or (
            self.search == "adaptive" and not kwargs["word_timestamps"]
        ):
            kwargs.update(beam_size=1, temperature=0.0)
        if self.search == "beam-once":
            kwargs["temperature"] = 0.0
        return self.model.transcribe(samples, **kwargs)


def paced_events(source):
    """Keep the detector running while the consumer decodes. Fail on backlog."""
    events = queue.Queue(maxsize=8)
    done = threading.Event()

    def collect():
        try:
            for item in source:
                if done.is_set():
                    return
                events.put_nowait(item)
        except queue.Full:
            error = RuntimeError("benchmark overrun, discard this trial")
        except Exception as exc:  # noqa: BLE001 - re-raised on the consumer thread
            error = exc
        else:
            error = None
        while not done.is_set():
            try:
                events.put(error, timeout=0.1)
                return
            except queue.Full:
                continue

    thread = threading.Thread(target=collect, daemon=True)
    thread.start()
    try:
        while (item := events.get()) is not None:
            if isinstance(item, Exception):
                raise item
            if item.reason not in ("preview", "draft", "probe") or events.empty():
                yield item
    finally:
        done.set()
        thread.join()


def evaluate(session, items, *, clock=None, include_text=False):
    """One candidate at a time. Translate once, only after a matching pause."""
    rows, attempts, text = [], [], []
    previous_end = 0
    candidate = None
    for item in items:
        key = (item.offset_ms, item.voice_end_ms)
        hit = (
            item.reason == "pause"
            and candidate is not None
            and key == candidate[0]
            and bool(candidate[1].fragments)
        )
        if hit:
            _, speech, cost = candidate
            attempts[-1]["used"] = True
        else:
            start = time.monotonic()
            speech = session.recognize_live(
                speech_level(item.pcm),
                item.offset_ms,
                overlap_ms=max(0, previous_end - item.offset_ms),
            )
            cost = 1000 * (time.monotonic() - start)
        if item.reason == "preview":
            candidate = (key, speech, cost)
            attempts.append({"at_ms": item.ready_ms, "asr_ms": cost, "used": False})
            continue
        candidate = None
        start = time.monotonic()
        cues = list(session.commit_live(speech))
        now = time.monotonic()
        previous_end = item.ready_ms
        text.extend(c.source_text for c in cues)
        rows.append(
            {
                "voice_end_ms": item.voice_end_ms,
                "ready_ms": item.ready_ms,
                "cues": len(cues),
                "reason": item.reason,
                "reused": hit,
                "asr_ms": cost,
                "native_ms": getattr(session.asr, "native_ms", None),
                "commit_ms": 1000 * (now - start),
                "delay_ms": 1000 * (now - clock) - item.voice_end_ms
                if clock is not None and cues
                else None,
            }
        )
        if include_text:
            rows[-1]["captions"] = [[c.source_text, c.target_text] for c in cues]
    return rows, attempts, "".join(text)


def run(args, stack):
    t = time.monotonic()
    if args.backend == "faster":
        model = Faster(args.asr, args.device, args.search)
    elif args.backend == "mlx":
        from mlx_asr import MLXWhisper

        model = MLXWhisper(args.asr)
    else:
        from kit_asr import whisperkit

        model = stack.enter_context(whisperkit(args.runner, args.asr, args.tokenizer))
    mt = None
    if args.mt:
        from llama_cpp import Llama

        mt = Llama(model_path=str(args.mt), n_ctx=2048, n_gpu_layers=-1, verbose=False)
    loaded = time.monotonic() - t

    def session():
        return Pipeline.from_engines(
            model, mt, source="ja", target="zh" if args.mt else "ja", context=True
        )

    detector = SileroVAD()
    with wave.open(str(args.wav), "rb") as wav:
        first = next(phrases(RawWave(wav), 45, detector, low_latency=True), None)
        if first is None:
            raise ValueError("no speech")
        start = time.monotonic()
        evaluate(session(), [first])
        warm = time.monotonic() - start
        reference = (
            args.reference.read_text(encoding="utf-8") if args.reference else None
        )
        for trial in range(1, args.repeat + 1):
            detector.reset()
            wav.rewind()
            reader = PacedWave(wav) if args.paced else RawWave(wav)
            source = phrases(
                reader,
                45,
                detector,
                low_latency=True,
                overlap_ms=args.overlap_ms,
                preview=args.preview,
            )
            rows, attempts, text = evaluate(
                session(),
                paced_events(source) if args.paced else source,
                clock=reader.start if args.paced else None,
                include_text=args.include_text,
            )
            delays = [r["delay_ms"] for r in rows if r["delay_ms"] is not None]
            data = {
                "trial": trial,
                "backend": args.backend,
                "model": args.asr.name,
                "search": args.search if args.backend == "faster" else None,
                "preview": args.preview,
                "paced": args.paced,
                "translation": bool(args.mt),
                "overlap_ms": args.overlap_ms,
                "load_s": loaded,
                "warmup_s": warm,
                "peak_rss_mib": rss_mib(),
                "asr_p50_ms": statistics.median(r["asr_ms"] for r in rows),
                "delay_p50_ms": statistics.median(delays) if delays else None,
                "cer_pct": cer(reference, text) if reference is not None else None,
                "attempts": attempts,
                "wasted_asr_ms": sum(a["asr_ms"] for a in attempts if not a["used"]),
                "rows": rows,
            }
            if args.backend == "kit":
                data["helper_peak_rss_mib"] = model.rss
            if args.include_text:
                data["transcript"] = text
            print(json.dumps(data, ensure_ascii=False), flush=True)


class RawWave(PacedWave):
    """Read the same validated input at maximum speed."""

    def read(self, size):
        return self.wav.readframes(size // 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path, help="16 kHz mono PCM16 Japanese WAV")
    parser.add_argument("--asr", type=Path, required=True)
    parser.add_argument("--backend", choices=("faster", "mlx", "kit"), default="faster")
    parser.add_argument("--device", choices=("mps", "cpu", "cuda"), default="mps")
    parser.add_argument(
        "--search",
        choices=("standard", "greedy", "adaptive", "beam-once"),
        default="standard",
    )
    parser.add_argument("--overlap-ms", type=int, default=960)
    parser.add_argument("--runner", type=Path)
    parser.add_argument("--tokenizer", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument(
        "--mt", type=Path, help="also translate to Chinese with this local GGUF"
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--preview", choices=("off", "guard", "broad"), default="off")
    parser.add_argument("--paced", action="store_true")
    parser.add_argument("--include-text", action="store_true")
    args = parser.parse_args()
    if not 0 <= args.overlap_ms <= 1500:
        parser.error("overlap must be 0 to 1500 ms")
    if not args.asr.is_dir() or args.repeat < 1:
        parser.error("provide a local ASR directory and at least one trial")
    if args.backend == "kit" and (not args.runner or not args.tokenizer):
        parser.error("WhisperKit needs --runner and --tokenizer")
    if args.backend != "faster" and args.search != "standard":
        parser.error("--search experiments require faster-whisper")
    if args.preview != "off" and not args.paced:
        parser.error("preview runs require --paced")
    with ExitStack() as stack:
        run(args, stack)


if __name__ == "__main__":
    main()
