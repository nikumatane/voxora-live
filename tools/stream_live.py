"""Experimental Mac streaming captions. Use WAV for paced playback or pipe live PCM."""

import argparse
import json
import sys
import time
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path

from benchmark_live import Faster, RawWave, paced_events, rss_mib
from voxora_core import LANGUAGES, Glossary, Pipeline
from voxora_core.vad import SileroVAD

from voxora_live.cli import helper
from voxora_live.progressive import progressive
from voxora_live.replay import PacedWave
from voxora_live.speech import phrases
from voxora_live.stream import speech_level


@contextmanager
def open_wave(path):
    with wave.open(str(path), "rb") as wav:
        yield wav


def run(args, stack):
    from llama_cpp import Llama

    glossary = Glossary.load(args.glossary) if args.glossary else None
    if args.engine == "qwen":
        from voxora_live.qwen import QwenASR

        asr = QwenASR(args.asr)
    elif args.profile == "fast":
        from mlx_asr import MLXWhisper

        asr = MLXWhisper(args.asr)
    else:
        asr = Faster(args.asr, "mps", "beam-once" if args.beam_once else "standard")
    mt = Llama(model_path=str(args.mt), n_ctx=2048, n_gpu_layers=-1, verbose=False)

    def session():
        return Pipeline.from_engines(
            asr,
            mt,
            source=args.source,
            target=args.target,
            context=True,
            glossary=glossary,
        )

    if args.review:
        from context_worker import dispatch, start_worker

        from voxora_live.review import ReviewAudio

        worker = start_worker(stack, args)
    panel = stack.enter_context(helper("overlay")) if args.overlay else None
    detector = SileroVAD()
    if args.wav:
        wav = stack.enter_context(open_wave(args.wav))
        # Exclude initial compilation and prompt prefill. Discard all warm-up history.
        first = next(phrases(RawWave(wav), 45, detector, low_latency=True), None)
        if first is None:
            raise ValueError("no speech in input")
        warm = session()
        list(warm.commit_live(warm.recognize_live(speech_level(first.pcm))))
        detector.reset()
        wav.rewind()
        reader = PacedWave(wav)
        epoch = reader.start
    else:
        reader = sys.stdin.buffer
        epoch = time.monotonic()

    def publish(index, state, text):
        if not args.metrics_only:
            data = {
                "index": index,
                "state": state,
                "text": text,
                "at_ms": (time.monotonic() - epoch) * 1000,
            }
            print(json.dumps(data, ensure_ascii=False), flush=True)
        if panel:
            prefix = "≈ " if state == "draft" else ""
            line = prefix + " ".join(text.splitlines())
            panel.stdin.write((line + "\n").encode())
            panel.stdin.flush()

    if args.review:
        reader = ReviewAudio(reader, args.review_ms)
    events = phrases(
        reader,
        45,
        detector,
        overlap_ms=0 if args.engine == "qwen" else 320,
        low_latency=True,
        timed=True,
        preview="guard",
        adaptive=args.adaptive,
        draft=args.draft or args.agreement,
        agreement=args.agreement,
        dynamic=args.dynamic,
        confirmed=args.confirmed,
        longer=(args.engine == "qwen" or args.dynamic or args.confirmed)
        and args.profile == "quality",
        flush_idle=bool(args.review),
    )
    if args.review:
        events = dispatch(
            paced_events(reader.attach(events)), worker, epoch, args.metrics_only
        )
    else:
        events = paced_events(events)
    for row in progressive(
        session(),
        events,
        publish,
        agreement=args.agreement,
        dynamic=args.dynamic,
        confirmed=args.confirmed,
        details=args.include_source,
    ):
        row.pop("item", None)
        first, final = row.pop("first_s"), row.pop("final_s")
        if first is not None and args.wav:
            row["first_ms"] = (first - epoch) * 1000 - row["onset_ms"]
            row["final_ms"] = (final - epoch) * 1000 - row["end_ms"]
        row["peak_rss_mib"] = rss_mib()
        print(json.dumps(row), file=sys.stderr, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--wav", type=Path, help="16 kHz mono PCM16 WAV")
    inputs.add_argument(
        "--stdin", action="store_true", help="live 16 kHz mono PCM16-LE"
    )
    parser.add_argument("--engine", choices=("whisper", "qwen"), default="whisper")
    parser.add_argument(
        "--dynamic", action="store_true", help="retry uncertain prefixes on long speech"
    )
    parser.add_argument(
        "--confirmed",
        action="store_true",
        help="start earlier and require agreement in both languages",
    )
    parser.add_argument(
        "--include-source",
        action="store_true",
        help="include recognized text in window logs",
    )
    parser.add_argument("--profile", choices=("fast", "quality"), required=True)
    parser.add_argument("--source", choices=LANGUAGES, required=True)
    parser.add_argument("--target", choices=LANGUAGES, required=True)
    parser.add_argument("--asr", type=Path, required=True)
    parser.add_argument("--mt", type=Path, required=True)
    parser.add_argument(
        "--glossary",
        type=Path,
        help="local JSON object mapping source terms to translations",
    )
    parser.add_argument(
        "--adaptive", action="store_true", help="adjust the pause to speech probability"
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="show an unconfirmed translation after 1.6s of voiced frames",
    )
    parser.add_argument(
        "--beam-once",
        action="store_true",
        help="disable temperature retries on Quality",
    )
    parser.add_argument(
        "--agreement",
        action="store_true",
        help="only preview a translation prefix shared by two speech windows",
    )
    parser.add_argument(
        "--review",
        type=Path,
        help="optional local MLX Qwen3-ASR directory for background transcript correction",
    )
    parser.add_argument("--review-ms", type=int, default=6400, choices=(6400, 11000))
    parser.add_argument(
        "--review-terms",
        type=Path,
        help="UTF-8 source vocabulary for background Qwen recognition only",
    )
    parser.add_argument("--overlay", action="store_true")
    parser.add_argument(
        "--metrics-only", action="store_true", help="suppress subtitle JSON on stdout"
    )
    args = parser.parse_args()
    if args.review_terms and not args.review:
        parser.error("--review-terms requires --review")
    if args.glossary and args.review:
        parser.error("glossaries currently apply only to foreground translation")
    if (args.dynamic and (args.draft or args.agreement)) or (
        args.confirmed and (args.draft or args.agreement or args.dynamic)
    ):
        parser.error("select only one draft strategy")
    if args.include_source and args.metrics_only:
        parser.error("--include-source conflicts with --metrics-only")
    if args.engine == "qwen" and args.beam_once:
        parser.error("--beam-once requires Whisper")
    if args.review and not (args.review / "config.json").is_file():
        parser.error("--review requires a local Qwen3-ASR directory")
    if args.beam_once and args.profile != "quality":
        parser.error("--beam-once requires --profile quality")
    if not args.asr.is_dir() or not args.mt.is_file():
        parser.error("expected a local ASR directory and GGUF file")
    with ExitStack() as stack:
        run(args, stack)


if __name__ == "__main__":
    main()
