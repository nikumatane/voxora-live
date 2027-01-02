"""Local stage timings. The audio clock and monotonic wall time stay separate."""

import json
import sys
from dataclasses import dataclass, field
from time import monotonic_ns

from voxora_core import InferenceTiming


def emit(**event):
    # One write per line: the capture and overlay helpers share this pipe.
    sys.stderr.write(
        "voxora-metrics: " + json.dumps(event, separators=(",", ":")) + "\n"
    )


@dataclass(slots=True)
class DraftTiming:
    asr_ms: float = 0.0
    mt_ms: float = 0.0
    writes: list[int] = field(default_factory=list)
    streamed: int = 0
    early: bool = False


@dataclass(slots=True)
class BatchTiming:
    voice_ns: int | None
    vad_ms: float | None
    ready_ns: int = field(default_factory=monotonic_ns)
    start_ns: int = 0
    inference: InferenceTiming = field(default_factory=InferenceTiming)
    output_ms: float = 0
    first_ns: int | None = None
    overlay_write_ns: int | None = None
    draft: DraftTiming | None = None
    guard_ms: float = 0.0
    reused: bool = False

    def record(self, item, overlap, index, cues, dropped, overlay_index=None):
        finish = monotonic_ns()
        model = self.inference
        voice = self.voice_ns
        compute = (finish - self.start_ns) / 1e6
        asr = model.asr_setup_ms + model.asr_decode_ms
        other = compute - model.prep_ms - asr - model.mt_ms - self.output_ms
        return {
            "event": "batch",
            "index": index,
            "cues": cues,
            "dropped": dropped,
            "reason": item.reason,
            "offset_ms": item.offset_ms,
            "overlap_ms": overlap,
            "voice_end_ms": item.voice_end_ms,
            "ready_ms": item.ready_ms,
            "vad_ms": self.vad_ms,
            "wait_ms": (self.ready_ns - voice) / 1e6 if voice is not None else None,
            "queue_ms": (self.start_ns - self.ready_ns) / 1e6,
            "prep_ms": model.prep_ms,
            "asr_setup_ms": model.asr_setup_ms,
            "asr_decode_ms": model.asr_decode_ms,
            "mt_ms": model.mt_ms,
            "mt_calls": model.mt_calls,
            "output_ms": self.output_ms,
            "other_ms": other,
            "first_ms": (self.first_ns - voice) / 1e6
            if voice is not None and self.first_ns is not None
            else None,
            "total_ms": (finish - voice) / 1e6 if voice is not None and cues else None,
            "voice_ns": voice,
            "overlay_index": overlay_index,
            "overlay_write_ns": self.overlay_write_ns,
        }


class Monitor:
    def __init__(self):
        self.dropped = 0

    def drop(self):
        self.dropped += 1
