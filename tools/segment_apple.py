"""Segment local Mandarin SpeechTranscriber updates, optionally translating them."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import monotonic

from voxora_core import LANGUAGES, LiveRecognition, Pipeline

from voxora_live.apple_stream import AppleSegmenter


def events(stream, profile, start):
    segmenter = AppleSegmenter(profile)
    for line in stream:
        row = json.loads(line)
        if row["event"] == "ready":
            if not row["locale"].startswith("zh"):
                raise ValueError("expected Mandarin SpeechTranscriber output")
            start()
        if row["event"] != "update":
            continue
        if "text" not in row:
            raise ValueError("use benchmark-apple with --include-text")
        yield from segmenter.feed(row)


def translate(session, source, publish, *, clock, include_source=False):
    """Translate the draft and final separately. Only commits can advance history."""
    draft = ""
    first = None
    preview_ms = 0
    for item in source:
        i, state = item["index"], item["state"]
        onset, end = item["start_ms"], item["end_ms"]
        if state == "clear":
            if first is not None:
                publish(i, state, "")
            draft, first, preview_ms = "", None, 0
            continue
        recognition = LiveRecognition("zh", ((onset, end, item["text"]),))
        start = clock()
        if state == "draft":
            draft = " ".join(c.target_text for c in session.preview_live(recognition))
            preview_ms = clock() - start
            if draft:
                first = publish(i, state, draft)
            continue
        last = first

        def update(text, i=i, draft=draft):
            nonlocal last, first
            if sum(c.isalnum() for c in text) < 2 or draft.startswith(text):
                return
            if last is not None and clock() - last < 80:
                return
            last = publish(i, "partial", text)
            if first is None:
                first = last

        final = " ".join(
            c.target_text for c in session.commit_live(recognition, on_update=update)
        )
        done = publish(i, "final", final)
        yield {
            "index": i,
            "reason": item["reason"],
            "onset_ms": onset,
            "end_ms": end,
            "ready_ms": item["audio_ms"],
            "trigger_ms": item["at_ms"],
            "first_ms": (first if first is not None else done) - onset,
            "final_ms": done - end,
            "mt_ms": done - start,
            "draft_mt_ms": preview_ms,
            "cues": 1,
            **({"source_text": item["text"]} if include_source else {}),
        }
        draft, first, preview_ms = "", None, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, choices=["fast", "quality"])
    parser.add_argument(
        "--reader", type=Path, help="compiled benchmark-apple executable"
    )
    parser.add_argument("--wav", type=Path)
    parser.add_argument("--mt", type=Path, help="local Hy-MT GGUF")
    parser.add_argument("--target", choices=LANGUAGES, default="en")
    parser.add_argument("--include-source", action="store_true")
    parser.add_argument("--metrics-only", action="store_true")
    args = parser.parse_args()
    if not any((args.reader, args.wav, args.mt)):
        if args.include_source or args.metrics_only:
            parser.error("stdin mode emits source events only")
        for event in events(sys.stdin, args.profile, lambda: None):
            print(json.dumps(event, ensure_ascii=False), flush=True)
        return
    if not all((args.reader, args.wav, args.mt)):
        parser.error("translation requires --reader, --wav and --mt")
    if args.metrics_only and args.include_source:
        parser.error("--include-source conflicts with --metrics-only")

    from llama_cpp import Llama

    mt = Llama(model_path=str(args.mt), n_gpu_layers=-1, n_ctx=2048, verbose=False)

    def session():
        return Pipeline.from_engines(
            None, mt, source="zh", target=args.target, context=True
        )

    session().translate_text("我们都需要一点耐心。")
    epoch = None

    def start():
        nonlocal epoch
        epoch = monotonic()

    def elapsed():
        if epoch is None:
            raise RuntimeError("missing speech reader start")
        return (monotonic() - epoch) * 1000

    def publish(index, state, text):
        at = elapsed()
        if not args.metrics_only:
            print(
                json.dumps(
                    {"index": index, "state": state, "text": text, "at_ms": at},
                    ensure_ascii=False,
                ),
                flush=True,
            )
        return at

    command = [args.reader.resolve(), "zh_CN", args.wav, "--include-text"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as child:
        stream = events(child.stdout, args.profile, start)
        for row in translate(
            session(),
            stream,
            publish,
            clock=elapsed,
            include_source=args.include_source,
        ):
            print(json.dumps(row, ensure_ascii=False), file=sys.stderr, flush=True)
        if child.wait():
            raise RuntimeError("speech reader failed")


if __name__ == "__main__":
    main()
