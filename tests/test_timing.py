"""Deterministic audio, queue and inference clocks without loading any models."""

import io
import json
from contextlib import redirect_stderr
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from voxora_live.speech import Phrase, phrases, split, transcribe
from voxora_live.stream import latest
from voxora_live.timing import BatchTiming, Monitor, emit

MS = 1_000_000


def pcm(ms, value=0):
    return value.to_bytes(2, "little", signed=True) * (16 * ms)


class TimingTests(TestCase):
    def test_wall_times_are_independent_of_audio_offsets_and_vad_cost(self):
        timing = BatchTiming(voice_ns=0, vad_ms=5.5, ready_ns=120 * MS)
        item = Phrase(4000, pcm(640), 4640, 4480, "pause", timing)
        session = Mock()
        with (
            patch("voxora_live.speech.monotonic_ns", side_effect=[145 * MS, 147 * MS]),
            patch("voxora_live.speech.speech_level", return_value=b"normalized"),
        ):
            [(frame, overlap, _)] = transcribe(session, [item])
        model = timing.inference
        session.transcribe_pcm.assert_called_once_with(
            b"normalized", 4000, live=True, overlap_ms=0, timing=model
        )
        self.assertEqual(model.prep_ms, 2.0)
        model.prep_ms += 2.5  # Core's own PCM conversion.
        model.asr_setup_ms, model.asr_decode_ms = 10, 130
        model.mt_ms, model.mt_calls = 42, 2
        timing.first_ns = 310 * MS
        timing.output_ms = 7.5
        timing.overlay_write_ns = 357 * MS
        with patch("voxora_live.timing.monotonic_ns", return_value=359 * MS):
            record = timing.record(
                frame, overlap, index=4, cues=2, dropped=1, overlay_index=3
            )
        self.assertEqual(record["wait_ms"], 120)
        self.assertEqual(record["queue_ms"], 25)
        self.assertEqual(record["first_ms"], 310)
        self.assertEqual(record["total_ms"], 359)
        self.assertEqual(record["prep_ms"], 4.5)
        self.assertEqual(record["mt_calls"], 2)
        self.assertEqual(record["other_ms"], 20)
        self.assertEqual(record["vad_ms"], 5.5)
        self.assertEqual(record["overlay_index"], 3)
        self.assertEqual(record["overlay_write_ns"], 357 * MS)
        self.assertEqual(record["dropped"], 1)
        with redirect_stderr(io.StringIO()) as log:
            emit(**record)
        line = log.getvalue()
        self.assertTrue(line.startswith("voxora-metrics: "))
        self.assertEqual(json.loads(line.removeprefix("voxora-metrics: ")), record)

    def test_vad_times_track_last_voiced_arrival_and_reset_per_window(self):
        # A pre-roll frame, three voiced frames and twenty quiet frames, then EOF speech.
        raw = pcm(32) + pcm(96, 500) + pcm(640) + pcm(32) + pcm(96, 500)
        ticks = [i * 32 * MS + cost for i in range(1, 29) for cost in (0, 250_000)]

        def detect(frame):
            return 0.9 if any(frame) else 0.0

        with patch("voxora_live.speech.monotonic_ns", side_effect=ticks):
            first, second = phrases(io.BytesIO(raw), 45, detect, timed=True)
        self.assertEqual(
            (first.reason, first.ready_ms, first.voice_end_ms), ("pause", 768, 128)
        )
        self.assertEqual(first.timing.voice_ns, 128 * MS)
        self.assertEqual(first.timing.vad_ms, 23 * 0.25)
        self.assertEqual(second.reason, "eof")
        self.assertEqual(second.timing.voice_ns, 896 * MS)
        self.assertEqual(second.timing.vad_ms, 3 * 0.25)
        self.assertIsNot(first.timing.inference, second.timing.inference)

    def test_rms_keeps_internal_vad_and_does_not_invent_an_endpoint(self):
        raw = pcm(100, 500)
        [item] = split(io.BytesIO(raw), 45, "rms", 960, timed=True)
        t = item.timing
        session = Mock()
        with patch("voxora_live.speech.speech_level", return_value=raw):
            [(_, overlap, _)] = transcribe(session, [item])
        session.transcribe_pcm.assert_called_once_with(raw, 0, timing=t.inference)
        self.assertEqual(item.ready_ms, 100)
        t.first_ns = t.start_ns
        result = t.record(item, overlap, index=1, cues=1, dropped=0)
        for key in (
            "voice_ns",
            "voice_end_ms",
            "wait_ms",
            "first_ms",
            "total_ms",
            "vad_ms",
        ):
            self.assertIsNone(result[key], key)

    def test_no_captions_have_no_display_latency(self):
        t = BatchTiming(voice_ns=4 * MS, vad_ms=1.0, ready_ns=8 * MS, start_ns=9 * MS)
        item = Phrase(0, pcm(100), 100, 96, "eof", t)
        with patch("voxora_live.timing.monotonic_ns", return_value=11 * MS):
            result = t.record(item, 0, index=1, cues=0, dropped=0)
        self.assertIsNone(result["first_ms"])
        self.assertIsNone(result["total_ms"])
        self.assertEqual(result["wait_ms"], 4)
        self.assertEqual(result["queue_ms"], 1)

    def test_backlog_counts_only_evicted_windows(self):
        release, queued = Event(), Event()
        monitor = Monitor()

        def produce():
            yield (0, b"")
            release.wait(timeout=2)
            for i in range(1, 6):
                yield (i, b"")
            queued.set()

        with redirect_stderr(io.StringIO()):
            stream = latest(produce(), on_drop=monitor.drop)
            self.assertEqual(next(stream)[0], 0)
            self.assertEqual(monitor.dropped, 0)
            release.set()
            self.assertTrue(queued.wait(timeout=2))
            self.assertEqual([item[0] for item in stream], [4, 5])
        self.assertEqual(monitor.dropped, 3)
