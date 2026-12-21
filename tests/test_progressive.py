"""Deterministic VAD, prefix updates and confirmation with no model or device."""

import io
import unittest
from unittest.mock import Mock

from voxora_core import Cue, LiveRecognition

from voxora_live.progressive import progressive
from voxora_live.speech import Phrase, phrases


def pcm(ms, value=500):
    return value.to_bytes(2, "little") * (ms * 16)


def split(raw, quiet=0.0, **options):
    return list(
        phrases(
            io.BytesIO(raw),
            45,
            lambda f: 0.9 if any(f) else quiet,
            low_latency=True,
            **options,
        )
    )


def event(reason, ready, voice):
    return Phrase(0, pcm(ready), ready, voice, reason, voice_start_ms=0)


class ProgressiveTests(unittest.TestCase):
    def test_prefix_reads_only_arrived_audio_once_per_window(self):
        raw = pcm(320, 0) + pcm(4992 + 2048) + pcm(480, 0)
        normal = split(raw)
        stream = split(raw, draft=True)
        self.assertEqual([x for x in stream if x.reason != "draft"], normal)
        a, b = [x for x in stream if x.reason == "draft"]
        self.assertEqual(a.ready_ms, 1920)
        self.assertEqual(b.ready_ms, 1920 + 4992)
        for item in (a, b):
            self.assertEqual(item.pcm, raw[item.offset_ms * 32 : item.ready_ms * 32])
        self.assertEqual(split(raw, timed=True)[0].voice_start_ms, 320)

    def test_adaptive_distinguishes_uncertain_gaps_and_clear_replies(self):
        raw = pcm(2176) + pcm(128, 0) + pcm(640) + pcm(480, 0)
        self.assertEqual(len(split(raw, 0.25, adaptive=True)), 1)
        self.assertEqual(len(split(raw, 0.05, adaptive=True)), 2)
        raw = pcm(1280) + pcm(512, 0)
        self.assertEqual(split(raw, adaptive=True)[0].ready_ms, 1600)
        self.assertEqual(split(raw, 0.28, adaptive=True)[0].ready_ms, 1728)
        with self.assertRaisesRegex(ValueError, "low latency"):
            list(phrases(io.BytesIO(raw), 45, lambda _: 0.9, adaptive=True))

    def setUp(self):
        self.session = Mock()
        self.session.recognize_live.return_value = LiveRecognition(
            "en", ((0, 800, "source"),)
        )
        self.output = []
        self.t = 0

    def clock(self):
        self.t += 0.1
        return self.t

    def run_events(self, *events):
        return list(
            progressive(
                self.session,
                events,
                lambda *row: self.output.append(row),
                clock=self.clock,
            )
        )

    def test_committed_prefix_is_replaced_without_duplicating_previous_cues(self):
        def tentative(r, *, on_update):
            on_update("嗯")
            on_update("明天")
            yield Cue(0, 100, "a", "明天")

        def confirmed(r, *, on_update):
            on_update("不是明天")
            yield Cue(0, 500, "a", "不是明天")
            on_update("后天")
            yield Cue(500, 800, "b", "后天。")

        self.session.preview_live.side_effect = tentative
        self.session.commit_live.side_effect = confirmed
        (row,) = self.run_events(event("draft", 1600, 1600), event("pause", 2304, 2208))
        self.assertEqual(
            self.output,
            [
                (1, "draft", "明天"),
                (1, "partial", "不是明天"),
                (1, "partial", "不是明天 后天"),
                (1, "final", "不是明天 后天。"),
            ],
        )
        self.assertEqual(row["cues"], 2)
        self.assertLess(row["first_s"], row["final_s"])
        self.assertEqual(self.session.recognize_live.call_count, 2)
        self.session.commit_live.assert_called_once()

    def test_abandoned_draft_is_cleared_and_not_counted(self):
        def draft(r, *, on_update):
            on_update("先行")
            return []

        self.session.preview_live.side_effect = draft
        self.session.commit_live.return_value = []
        (row,) = self.run_events(event("draft", 1600, 1600), event("eof", 1712, 1712))
        self.assertEqual(self.output, [(1, "draft", "先行"), (1, "clear", "")])
        self.assertIsNone(row["first_s"])
        self.assertIsNone(row["final_s"])

    def test_only_same_voice_end_can_reuse_guarded_decode(self):
        self.session.commit_live.return_value = [Cue(0, 350, "a", "是")]
        for voice, count in [(320, 1), (512, 2)]:
            self.session.reset_mock()
            (row,) = self.run_events(
                event("preview", 480, 320), event("pause", 960, voice)
            )
            self.assertEqual(self.session.recognize_live.call_count, count)
            self.assertEqual(row["reused"], count == 1)
            self.assertEqual(row["first_s"], row["final_s"])
            self.session.preview_live.assert_not_called()
