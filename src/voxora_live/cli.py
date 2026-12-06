"""Run a local subtitle pipeline on PCM or a macOS capture session."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import ExitStack, contextmanager

from .stream import latest, segments, speech_level


@contextmanager
def helper(*args):
    command = [os.environ.get("VOXORA_MAC", "voxora-mac"), *args]
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE if args[0] == "capture" else None,
    ) as child:
        try:
            yield child
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()


def render(pipeline, phrases, *, bilingual, overlay=None):
    for offset, pcm in phrases:
        lines = []
        for cue in pipeline.transcribe_pcm(speech_level(pcm), offset):
            data = {
                "start_ms": cue.start_ms,
                "end_ms": cue.end_ms,
                "target_text": cue.target_text,
            }
            if bilingual:
                data["source_text"] = cue.source_text
            print(json.dumps(data, ensure_ascii=False), flush=True)
            if overlay:
                text = cue.target_text
                if bilingual and cue.source_text:
                    text = f"{cue.source_text}  ·  {text}"
                lines.append(" ".join(text.splitlines()))
        if lines:
            overlay.write(("  ".join(lines) + "\n").encode())
            overlay.flush()


def main(argv=None):
    from voxora_core import models
    from voxora_core.cli import add_model_args, build_pipeline

    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "models":
        return models.main(argv[1:])

    parser = argparse.ArgumentParser(
        description="Translate 16 kHz mono signed PCM (s16le) to JSON Lines."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--stdin", action="store_true", help="raw PCM on stdin (ordered, no drops)"
    )
    source.add_argument("--system", action="store_true", help="macOS system audio")
    source.add_argument("--app", metavar="BUNDLE_ID", help="macOS app audio only")
    parser.add_argument(
        "--overlay", action="store_true", help="show a macOS floating subtitle panel"
    )
    parser.add_argument("--bilingual", action="store_true", help="include source text")
    parser.add_argument(
        "--threshold", type=int, default=180, help="RMS silence threshold (1–32767)"
    )
    add_model_args(parser)
    args = parser.parse_args(argv)
    if not 1 <= args.threshold <= 32767:
        parser.error("--threshold must be between 1 and 32767")
    if args.app == "":
        parser.error("--app requires a bundle identifier")
    if sys.platform != "darwin" and (not args.stdin or args.overlay):
        parser.error(
            "system capture and overlay require macOS. Use --stdin on this platform."
        )
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        if args.asr is None or args.mt is None:
            asr, mt = models.selected_paths("live")
            args.asr = args.asr or asr
            args.mt = args.mt or mt
        pipeline = build_pipeline(args)
        with ExitStack() as stack:
            panel = stack.enter_context(helper("overlay")) if args.overlay else None
            if args.stdin:
                phrases = segments(sys.stdin.buffer, args.threshold)
            else:
                capture = stack.enter_context(
                    helper("capture", *([args.app] if args.app else []))
                )
                phrases = latest(segments(capture.stdout, args.threshold))
            render(
                pipeline,
                phrases,
                bilingual=args.bilingual,
                overlay=panel.stdin if panel else None,
            )
            if not args.stdin and capture.wait() != 0:
                raise RuntimeError("macOS audio capture stopped")
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"voxora-live: {exc}\n")
    return 0
