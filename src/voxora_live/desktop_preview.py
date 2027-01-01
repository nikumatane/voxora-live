"""Opt-in Qwen live trial for the existing Mac caption and metric protocols."""

import json
import os
import sys
from pathlib import Path
from time import monotonic_ns

from voxora_core import Pipeline, models
from voxora_core.vad import SileroVAD

from .overlay import Overlay
from .progressive import progressive
from .speech import phrases
from .stream import latest
from .timing import emit


def build_session(args, directory: Path):
    from voxora_core.cli import load_glossary

    glossary = load_glossary(args)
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
        asr,
        mt,
        source=args.source,
        target=args.target,
        context=args.context,
        glossary=glossary,
    )


def render(session, stream, threshold, *, monitor, bilingual, overlay, status=None):
    started = monotonic_ns()
    dynamic = overlay is not None
    panel = Overlay(overlay) if dynamic else None
    # Old desktop builds only append records and cannot replace a sentence.
    english = session.source == "en"
    reconnect = bool(english and session.context and panel and panel.structured)
    events = phrases(
        stream,
        threshold,
        SileroVAD(),
        low_latency=True,
        timed=monitor is not None,
        overlap_ms=0,
        preview="guard",
        adaptive=True,
        conversational=english,
        draft=dynamic,
        dynamic=dynamic,
    )
    if monitor:
        emit(event="splitter", vad_load_ms=(monotonic_ns() - started) / 1e6)
    events = latest(
        events,
        on_drop=monitor.drop if monitor else None,
        on_idle=status.tick if status else None,
        speculative=lambda item: item.reason in ("probe", "preview", "draft"),
    )
    previous_id = draft_id = 0
    final = ""

    def publish(index, state, text):
        nonlocal final, draft_id
        if state == "final":
            final = text
        elif panel:
            if state == "clear":
                panel.show(draft_id, "", phase="cancel")
                return
            draft_id = previous_id if state == "revision" else index
            phase = "draft" if panel.structured or state == "draft" else "final"
            panel.show(draft_id, text, phase=phase)

    for row in progressive(
        session, events, publish, dynamic=dynamic, details=True, reconnect=reconnect
    ):
        item = row["item"]
        timing = item.timing
        if final:
            if status:
                status.caption()
                status = None
            start = monotonic_ns()
            record = {
                "start_ms": row["start_ms"],
                "end_ms": item.voice_end_ms,
                "target_text": final,
            }
            if row["joined"]:
                record["replace_previous"] = True
            else:
                previous_id = row["index"]
            source = row["source_text"]
            if bilingual:
                record["source_text"] = source
            print(json.dumps(record, ensure_ascii=False), flush=True)
            if timing:
                timing.first_ns = monotonic_ns()
            if panel:
                if timing:
                    timing.overlay_write_ns = monotonic_ns()
                panel.show(previous_id, final, source if bilingual else "")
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
                    panel.index if panel and final else None,
                ),
                draft_mt_ms=row["draft_mt_ms"],
                joined=row["joined"],
                voice_start_ms=row["onset_ms"],
                # Monotonic publish time relative to the last voiced frame,
                # plus the span in the input sample clock. No text in metrics.
                onset_to_first_ms=(
                    row["first_s"] * 1000
                    - timing.voice_ns / 1e6
                    + item.voice_end_ms
                    - item.voice_start_ms
                    if final and panel
                    else None
                ),
                cumulative_asr_ms=row["asr_ms"],
            )
        final = ""
