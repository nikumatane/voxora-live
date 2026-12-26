"""Opt-in Qwen live trial for the existing Mac caption and metric protocols."""

import json
import os
import sys
from pathlib import Path
from time import monotonic_ns

from voxora_core import Pipeline, models
from voxora_core.vad import SileroVAD

from .progressive import progressive
from .speech import phrases
from .stream import latest
from .timing import emit


def build_session(args, directory: Path):
    if site := os.environ.get("VOXORA_TRIAL_SITE"):
        if not Path(site).is_absolute() or not Path(site).is_dir():
            raise ValueError("VOXORA_TRIAL_SITE 需要本地依赖目录的绝对路径")
        # Add only to this translation subprocess, after the app's own packages.
        sys.path.append(site)
    try:
        from .qwen import QwenASR

        asr = QwenASR(directory)
        mt = None
        if args.source != args.target:
            from llama_cpp import Llama

            path = args.mt or models.selected_paths("live")[1]
            mt = Llama(
                model_path=str(path),
                n_gpu_layers=args.mt_gpu_layers,
                n_ctx=2048,
                verbose=False,
            )
    except ImportError as exc:
        raise RuntimeError(f"Qwen3-ASR 试用缺少本地依赖。{exc}") from exc

    return Pipeline.from_engines(
        asr, mt, source=args.source, target=args.target, context=args.context
    )


def render(session, stream, threshold, *, monitor, bilingual, overlay):
    started = monotonic_ns()
    dynamic = overlay is not None
    events = phrases(
        stream,
        threshold,
        SileroVAD(),
        low_latency=True,
        timed=monitor is not None,
        overlap_ms=0,
        preview="guard",
        adaptive=True,
        draft=dynamic,
        dynamic=dynamic,
    )
    if monitor:
        emit(event="splitter", vad_load_ms=(monotonic_ns() - started) / 1e6)
    events = latest(
        events,
        on_drop=monitor.drop if monitor else None,
        speculative=lambda item: item.reason in ("probe", "preview", "draft"),
    )
    overlay_index = 0
    final = ""

    def show(text):
        nonlocal overlay_index
        if text:
            overlay_index += 1
        overlay.write((text + "\n").encode())
        overlay.flush()

    def publish(index, state, text):
        nonlocal final
        # Swift history appends each JSON row. Only its floating overlay
        # supports in-place replacement by a draft, a partial or a clear.
        if state == "final":
            final = text
        elif overlay:
            show(("≈ " if state == "draft" else "") + " ".join(text.splitlines()))

    for row in progressive(session, events, publish, dynamic=dynamic, details=True):
        item = row["item"]
        timing = item.timing
        if final:
            start = monotonic_ns()
            record = {
                "start_ms": item.offset_ms,
                "end_ms": item.voice_end_ms,
                "target_text": final,
            }
            source = row["source_text"]
            if bilingual:
                record["source_text"] = source
            print(json.dumps(record, ensure_ascii=False), flush=True)
            if timing:
                timing.first_ns = monotonic_ns()
            if overlay:
                line = " ".join(final.splitlines())
                if bilingual and source and source != final:
                    line = " ".join(source.splitlines()) + "\u2028" + line
                if timing:
                    timing.overlay_write_ns = monotonic_ns()
                show(line)
            if timing:
                timing.output_ms += (monotonic_ns() - start) / 1e6
        if timing:
            emit(
                **timing.record(
                    item,
                    0,
                    row["index"],
                    int(bool(final)),
                    monitor.dropped,
                    overlay_index if overlay and final else None,
                ),
                draft_mt_ms=row["draft_mt_ms"],
                cumulative_asr_ms=row["asr_ms"],
            )
        final = ""
