"""Run a local subtitle pipeline on PCM or a macOS capture session."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from itertools import pairwise
from pathlib import Path
from time import monotonic_ns

from .continuation import CaptionRevision
from .overlay import Overlay, draft_source, extension_source, leading_clause
from .signal_status import SignalStatus
from .speech import DEFAULT_OVERLAP_MS, Phrase, split, transcribe
from .stream import latest, speech_level
from .timing import DraftTiming, Monitor, emit


@contextmanager
def helper(*args, timed=False):
    command = [os.environ.get("VOXORA_MAC", "voxora-mac"), *args]
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        env={**os.environ, "VOXORA_TIMING": "1" if timed else "0"},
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


def _preview_windows(pipeline, phrases, panel, bilingual, revision):
    """Keep one tentative reading out of cue history and the overlap clock."""
    index = draft_id = 1
    pending = None
    extension = None
    for item in phrases:
        if pending and item.offset_ms != pending.offset_ms:
            # The live queue dropped the matching final under load.
            if pending.shown_ns:
                panel.show(draft_id, "", phase="cancel")
            pending = None
        if isinstance(item, Phrase) and item.reason == "preview":
            yield item
            continue
        if isinstance(item, Phrase) and item.reason in ("draft", "extend"):
            if item.reason == "extend":
                if not extension or not pending or not pending.shown_ns:
                    continue
            elif pending and pending.shown_ns:
                continue
            start = monotonic_ns()
            recognition = pipeline.recognize_live(
                speech_level(item.pcm), item.offset_ms, draft=True
            )
            decoded = monotonic_ns()
            if item.reason == "extend":
                prefix, first = extension
                extension = None
                pending.asr_ms += (decoded - start) / 1e6
                source = draft_source(recognition)
                suffix = (
                    extension_source(prefix, source)
                    if recognition.language == "en"
                    else ""
                )
                if suffix:
                    extra = leading_clause(pipeline.translate_text(suffix))
                    pending.mt_ms += (monotonic_ns() - decoded) / 1e6
                    if not extra:
                        continue
                    panel.show(
                        draft_id,
                        f"{first}，{extra}",
                        source if bilingual else "",
                        phase="draft",
                    )
                    pending.extended_ns = monotonic_ns()
                continue
            # Keep the same temporary ID until we know if the previous
            # caption should be replaced. A separate final clears it too.
            draft_id = index
            source = draft_source(recognition)
            combined = None
            if revision and revision.adjacent(item):
                draft_id = index - 1
                if source and recognition.language == "en":
                    combined = revision.combine(
                        item, recognition.fragments[0][1], source
                    )
                    if combined:
                        source = combined[2]
            extension = None
            target = source
            if source and recognition.language != pipeline.target:
                target = pipeline.translate_text(source)
                if not combined:
                    first = leading_clause(target)
                    # A coordinated action cut short by the first decode can
                    # grow in place. Only append after both languages have a
                    # boundary. Never extend a cross-window correction.
                    left, conjunction, _ = source.partition(" and ")
                    if (
                        recognition.language == "en"
                        and pipeline.target == "zh"
                        and pending is None
                        and conjunction
                        and len(left.split()) >= 4
                        and target.startswith(first + "，")
                    ):
                        extension = (source, first)
                        source = left
                    target = first
            done = monotonic_ns()
            shown = None
            if target:
                if not bilingual:
                    source = ""
                panel.show(
                    draft_id, target, source if source != target else "", phase="draft"
                )
                shown = monotonic_ns()
            pending = DraftTiming(
                item.offset_ms,
                shown,
                (decoded - start) / 1e6 + (pending.asr_ms if pending else 0),
                (done - decoded) / 1e6 + (pending.mt_ms if pending else 0),
            )
            continue
        if pending and item.timing:
            item.timing.draft = pending
        before = panel.index
        yield item
        if pending and pending.shown_ns and panel.index == before:
            panel.show(draft_id, "", phase="cancel")
        pending = None
        index += 1
    if pending and pending.shown_ns:
        panel.show(draft_id, "", phase="cancel")


def render(
    pipeline,
    phrases,
    *,
    bilingual,
    overlay=None,
    monitor=None,
    status=None,
    corrections=True,
):
    panel = Overlay(overlay) if overlay else None
    revision = None
    if panel and panel.structured and not panel.per_cue:
        if corrections and pipeline.context is True and pipeline.target != "en":
            revision = CaptionRevision()
        phrases = _preview_windows(pipeline, phrases, panel, bilingual, revision)
    windows = transcribe(pipeline, phrases, revision=revision)
    for index, (item, shared, cues) in enumerate(windows, 1):
        joined = bool(revision and revision.joined)
        timing = item.timing if monitor else None
        count = 0
        sources, targets = [], []
        for cue in cues:
            if status:
                status.caption()
                status = None
            start = monotonic_ns() if timing else 0
            count += 1
            data = {
                "start_ms": cue.start_ms,
                "end_ms": cue.end_ms,
                "target_text": cue.target_text,
            }
            if joined and count == 1:
                data["replace_previous"] = True
            if bilingual:
                data["source_text"] = cue.source_text
            print(json.dumps(data, ensure_ascii=False), flush=True)
            if timing and count == 1:
                timing.first_ns = monotonic_ns()
            if panel and panel.per_cue:
                # List layouts retain every cue. Single-line panels must
                # group a batch so later cues don't immediately erase it.
                if timing:
                    timing.overlay_write_ns = monotonic_ns()
                panel.show(
                    panel.index + 1,
                    cue.target_text,
                    cue.source_text if bilingual else "",
                )
            elif panel:
                target = " ".join(cue.target_text.splitlines())
                targets.append(target)
                if bilingual and cue.source_text:
                    source = " ".join(cue.source_text.splitlines())
                    if source != target:
                        sources.append(source)
            if timing:
                timing.output_ms += (monotonic_ns() - start) / 1e6
        if targets:
            start = monotonic_ns() if timing else 0
            if timing:
                timing.overlay_write_ns = monotonic_ns()
            panel.show(index - int(joined), "  ".join(targets), "  ".join(sources))
            if timing:
                timing.output_ms += (monotonic_ns() - start) / 1e6
        if timing:
            record = timing.record(
                item,
                shared,
                index,
                count,
                monitor.dropped,
                panel.index if panel and count else None,
            )
            if panel and count and item.voice_start_ms is not None:
                draft = timing.draft
                # List layouts send each cue immediately. overlay_write_ns
                # points to the last one, so use the first cue's timestamp.
                first = timing.first_ns if panel.per_cue else timing.overlay_write_ns
                updates = []
                if draft and draft.shown_ns:
                    first = draft.shown_ns
                    updates.append(first)
                    if draft.extended_ns:
                        updates.append(draft.extended_ns)
                updates.append(timing.overlay_write_ns)
                record.update(
                    joined=joined,
                    draft_updates=len(updates) - 1,
                    longest_draft_gap_ms=max(
                        ((end - start) / 1e6 for start, end in pairwise(updates)),
                        default=None,
                    ),
                    voice_start_ms=item.voice_start_ms,
                    onset_to_first_ms=(first - timing.voice_ns) / 1e6
                    + item.voice_end_ms
                    - item.voice_start_ms,
                    cumulative_asr_ms=record["asr_setup_ms"]
                    + record["asr_decode_ms"]
                    + timing.guard_ms
                    + (draft.asr_ms if draft else 0),
                    guard_asr_ms=timing.guard_ms,
                    guard_reused=timing.reused,
                    draft_mt_ms=draft.mt_ms if draft else 0,
                )
            emit(**record)


def parse_options(parser, argv=None):
    from voxora_core.cli import add_model_args

    parser.add_argument(
        "--no-metrics", action="store_true", help="disable local stage timings"
    )
    parser.add_argument("--vad", choices=["silero", "rms"], default="silero")
    parser.add_argument(
        "--low-latency",
        action="store_true",
        help="end Silero phrases on shorter pauses, which may split a sentence",
    )
    parser.add_argument(
        "--overlap-ms",
        type=int,
        default=DEFAULT_OVERLAP_MS,
        help="audio to reuse after a forced Silero split (0–1500 ms, default 960)",
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=180,
        help="minimum RMS at speech onset (1–32767)",
    )
    add_model_args(parser)
    args = parser.parse_args(argv)
    if args.low_latency and args.vad != "silero":
        parser.error("--low-latency requires --vad silero")
    if not 1 <= args.threshold <= 32767:
        parser.error("--threshold must be between 1 and 32767")
    if not 0 <= args.overlap_ms <= 1500:
        parser.error("--overlap-ms must be between 0 and 1500")
    return args


def build_session(args):
    from voxora_core import models
    from voxora_core.cli import build_pipeline

    if args.asr is None or args.mt is None:
        asr, mt = models.selected_paths("live")
        args.asr = args.asr or asr
        args.mt = args.mt or mt
    return build_pipeline(args)


def _duration_ms(media: Path) -> int | None:
    """Check the file before loading weights. Some streams have no duration."""
    import av

    if not media.is_file():
        raise FileNotFoundError(f"找不到媒体文件：{media}")
    with av.open(str(media), options={"protocol_whitelist": "file"}) as container:
        if not container.streams.audio:
            raise ValueError("媒体文件没有音轨")
        if container.duration is not None and container.duration > 0:
            return round(container.duration * 1000 / av.time_base)
    return None


def _file_command(argv):
    from voxora_core import write_srt
    from voxora_core.cli import add_model_args

    parser = argparse.ArgumentParser(
        prog="voxora-live file",
        description="Generate a local SRT and stream progress and previews as JSON Lines.",
    )
    parser.add_argument("media", type=Path)
    parser.add_argument("--output", "-o", type=Path, required=True)
    parser.add_argument("--bilingual", action="store_true")
    parser.add_argument(
        "--smart", action="store_true", help="join related fragments before translation"
    )
    add_model_args(parser)
    args = parser.parse_args(argv)

    def emit(event, **fields):
        # ASCII escapes preserve the JSON Lines framing on non-UTF-8 consoles.
        print(json.dumps({"event": event, **fields}), flush=True)

    def progress(ms):
        emit("progress", processed_ms=ms)

    def preview(session):
        found = False
        for cue in session.transcribe(args.media, smart=args.smart, progress=progress):
            found = True
            emit(
                "cue",
                start_ms=cue.start_ms,
                end_ms=cue.end_ms,
                source_text=cue.source_text,
                target_text=cue.target_text,
            )
            yield cue
        if not found:
            # Raising inside write_srt also removes the empty output.
            raise ValueError("未识别到语音，请检查音轨和原声语言")

    try:
        if args.output.exists():
            raise FileExistsError(f"文件已存在，请换一个输出文件名：{args.output}")
        emit("start", duration_ms=_duration_ms(args.media))
        count = write_srt(preview(build_session(args)), args.output, args.bilingual)
        emit("done", count=count)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"voxora-live: 文件处理失败。{exc}\n")
    return 0


def main(argv=None):
    from voxora_core import LANGUAGES, models

    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "models":
        return models.main(argv[1:])
    if argv and argv[0] == "file":
        return _file_command(argv[1:])
    if argv and argv[0] == "languages":
        from voxora_core.cli import main as core_main

        return core_main(argv)

    parser = argparse.ArgumentParser(
        description="Translate 16 kHz mono signed PCM (s16le) to JSON Lines.",
        epilog="For offline subtitles, use voxora-live file --help.",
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
    args = parse_options(parser, argv)
    if args.app == "":
        parser.error("--app requires a bundle identifier")
    if sys.platform != "darwin" and (not args.stdin or args.overlay):
        parser.error(
            "system capture and overlay require macOS. Use --stdin on this platform."
        )
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        timed = not args.no_metrics
        monitor = Monitor() if timed else None
        start = monotonic_ns()
        # Opt-in for this desktop launch only. Standard mode, automatic source
        # detection and explicit Whisper paths keep the selected engine.
        trial = (
            args.app
            and args.low_latency
            and args.source in LANGUAGES
            and args.asr is None
            and os.environ.get("VOXORA_TRIAL_QWEN")
        )
        if trial:
            from . import desktop_preview

            pipeline = desktop_preview.build_session(args, Path(trial))
        else:
            pipeline = build_session(args)
        if timed:
            emit(event="startup", model_load_ms=(monotonic_ns() - start) / 1e6)
        with ExitStack() as stack:
            panel = (
                stack.enter_context(helper("overlay", timed=timed))
                if args.overlay
                else None
            )
            if args.stdin:
                stream = sys.stdin.buffer
            else:
                capture = stack.enter_context(
                    helper("capture", *([args.app] if args.app else []), timed=timed)
                )
                stream = capture.stdout
            overlay = panel.stdin if panel else None
            status = (
                SignalStatus(stream, args.threshold) if timed and args.app else None
            )
            if status:
                stream = status
            if trial:
                desktop_preview.render(
                    pipeline,
                    stream,
                    args.threshold,
                    monitor=monitor,
                    bilingual=args.bilingual,
                    overlay=overlay,
                    status=status,
                )
            else:
                start = monotonic_ns()
                style = Overlay(overlay) if overlay else None
                long_preview = bool(
                    style
                    and style.structured
                    and not style.per_cue
                    and not args.stdin
                    and not args.low_latency
                    and args.vad == "silero"
                )
                phrases = split(
                    stream,
                    args.threshold,
                    args.vad,
                    args.overlap_ms,
                    low_latency=args.low_latency,
                    timed=timed,
                    long_preview=long_preview,
                )
                if timed:
                    emit(event="splitter", vad_load_ms=(monotonic_ns() - start) / 1e6)
                render(
                    pipeline,
                    phrases
                    if args.stdin
                    else latest(
                        phrases,
                        on_drop=monitor.drop if monitor else None,
                        on_idle=status.tick if status else None,
                        speculative=(
                            lambda item: item.reason in ("draft", "preview", "extend")
                        )
                        if long_preview
                        else None,
                    ),
                    monitor=monitor,
                    bilingual=args.bilingual,
                    overlay=overlay,
                    status=status,
                    corrections=long_preview,
                )
            if not args.stdin and capture.wait() != 0:
                raise RuntimeError("macOS audio capture stopped")
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"voxora-live: {exc}\n")
    return 0
