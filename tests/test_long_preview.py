"""Standard Whisper gets at most one preview. No audio device or models."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import Mock, patch

from voxora_core import Cue

from voxora_live.cli import render
from voxora_live.overlay import leading_clause
from voxora_live.speech import Phrase, phrases
from voxora_live.timing import Monitor


def windows(ms, *, enabled=True):
    pcm = b"\x00\x20" * (ms * 16) + bytes(800 * 32)
    return list(
        phrases(
            io.BytesIO(pcm),
            45,
            lambda frame: float(any(frame)),
            timed=True,
            long_preview=enabled,
        )
    )


class LongSpeech(TestCase):
    def test_original_short_pause_and_forced_overlap(self):
        self.assertEqual([e.reason for e in windows(2400)], ["pause"])
        old = windows(6400, enabled=False)
        self.assertEqual([e.reason for e in old], ["len", "pause"])
        first, final, tail = windows(9000)
        self.assertEqual(
            [p.reason for p in (first, final, tail)], ["draft", "len", "pause"]
        )
        self.assertEqual(final.ready_ms - tail.offset_ms, 960)
        self.assertTrue(final.pcm.startswith(first.pcm))
        self.assertEqual(final.pcm[-960 * 32 :], tail.pcm[: 960 * 32])

    def test_single_reading_is_provisional_until_the_natural_pause(self):
        prefix, final = windows(6400)
        self.assertEqual((prefix.reason, final.reason), ("draft", "pause"))
        self.assertEqual(prefix.offset_ms, final.offset_ms)
        self.assertEqual(final.voice_end_ms, 6400)
        self.assertLess(prefix.ready_ms, 4992)
        session = Mock()
        session.preview_live.return_value = [
            Cue(0, 3100, "First part, tentative ending", "前半句，暂时的结尾")
        ]
        session.transcribe_pcm.return_value = [Cue(0, 6400, "Whole", "完整译文")]
        panel, transcript, stats = io.BytesIO(), io.StringIO(), io.StringIO()
        with (
            patch.dict(
                os.environ, VOXORA_OVERLAY_V2="1", VOXORA_CAPTION_APPEARANCE="{}"
            ),
            redirect_stdout(transcript),
            redirect_stderr(stats),
        ):
            render(
                session,
                [prefix, final],
                bilingual=True,
                overlay=panel,
                monitor=Monitor(),
            )
        events = list(map(json.loads, panel.getvalue().splitlines()))
        self.assertEqual(
            [(e["id"], e["phase"], e["target"]) for e in events],
            [(1, "draft", "前半句"), (1, "final", "完整译文")],
        )
        self.assertEqual(events[0]["source"], "First part")
        self.assertEqual(json.loads(transcript.getvalue())["target_text"], "完整译文")
        self.assertNotIn("前半句", stats.getvalue())
        metric = json.loads(stats.getvalue().removeprefix("voxora-metrics: "))
        self.assertEqual(metric["overlay_index"], 2)
        self.assertIn("onset_to_first_ms", metric)
        session.transcribe_pcm.assert_called_once()
        self.assertTrue(session.transcribe_pcm.call_args.kwargs["smart"])
        self.assertEqual(session.transcribe_pcm.call_args.kwargs["overlap_ms"], 0)

    def test_cancel_preview_on_silent_final_dropped_final_or_eof(self):
        preview, final = windows(6400)
        next_turn = Phrase(8000, bytes(32000), 9000, 9000, "pause")
        for sequence in ([preview], [preview, final], [preview, next_turn]):
            with (
                self.subTest(length=len(sequence)),
                patch.dict(
                    os.environ, VOXORA_OVERLAY_V2="1", VOXORA_CAPTION_APPEARANCE="{}"
                ),
                redirect_stdout(io.StringIO()),
            ):
                session = Mock()
                session.preview_live.return_value = [Cue(0, 3100, "First", "试译")]
                session.transcribe_pcm.return_value = []
                panel = io.BytesIO()
                render(session, sequence, bilingual=False, overlay=panel)
                events = list(map(json.loads, panel.getvalue().splitlines()))
                self.assertEqual(
                    [(x["id"], x["phase"]) for x in events],
                    [(1, "draft"), (1, "cancel")],
                )

    def test_keep_numbers_intact(self):
        self.assertEqual(
            leading_clause("About 1,200.75 units, more follows"), "About 1,200.75 units"
        )
        self.assertEqual(leading_clause("价格是 8.99 元。继续"), "价格是 8.99 元。")
