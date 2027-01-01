"""Standard Whisper previews and a bounded extension. No audio device or models."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import Mock, patch

from voxora_core import Cue, LiveRecognition

from voxora_live.cli import render
from voxora_live.overlay import draft_source, leading_clause
from voxora_live.speech import Phrase, phrases, transcribe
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
        self.assertEqual(
            [e.reason for e in windows(2400)], ["draft", "preview", "pause"]
        )
        self.assertEqual([e.reason for e in windows(2400, enabled=False)], ["pause"])
        old = windows(6400, enabled=False)
        self.assertEqual([e.reason for e in old], ["len", "pause"])
        first, retry, extra, final, tail = windows(9000)
        self.assertEqual((extra.reason, extra.ready_ms), ("extend", 4096))
        self.assertEqual(retry.reason, "draft")
        self.assertEqual(
            [p.reason for p in (first, final, tail)], ["draft", "len", "pause"]
        )
        self.assertEqual(final.ready_ms - tail.offset_ms, 960)
        self.assertTrue(final.pcm.startswith(first.pcm))
        self.assertEqual(final.pcm[-960 * 32 :], tail.pcm[: 960 * 32])

    def test_single_reading_is_provisional_until_the_natural_pause(self):
        prefix, retry, extra, final = windows(6400)
        self.assertEqual((prefix.reason, final.reason), ("draft", "pause"))
        self.assertEqual(prefix.offset_ms, final.offset_ms)
        self.assertEqual(final.voice_end_ms, 6400)
        self.assertLess(prefix.ready_ms, 4992)
        session = Mock()
        session.recognize_live.return_value = LiveRecognition(
            "en", ((0, 2000, "The first part, tentative ending"),)
        )
        session.translate_text.return_value = "前半句，暂时的结尾"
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
                [prefix, retry, extra, final],
                bilingual=True,
                overlay=panel,
                monitor=Monitor(),
            )
        events = list(map(json.loads, panel.getvalue().splitlines()))
        self.assertEqual(
            [(e["id"], e["phase"], e["target"]) for e in events],
            [(1, "draft", "前半句"), (1, "final", "完整译文")],
        )
        self.assertEqual(events[0]["source"], "The first part")
        session.recognize_live.assert_called_once()
        self.assertTrue(session.recognize_live.call_args.kwargs["draft"])
        session.translate_text.assert_called_once_with("The first part")
        self.assertEqual(json.loads(transcript.getvalue())["target_text"], "完整译文")
        self.assertNotIn("前半句", stats.getvalue())
        metric = json.loads(stats.getvalue().removeprefix("voxora-metrics: "))
        self.assertEqual(metric["overlay_index"], 2)
        self.assertIn("onset_to_first_ms", metric)
        session.transcribe_pcm.assert_called_once()
        self.assertTrue(session.transcribe_pcm.call_args.kwargs["smart"])
        self.assertEqual(session.transcribe_pcm.call_args.kwargs["overlap_ms"], 0)

    def test_extend_a_confirmed_clause_without_rewriting_or_committing_the_draft(self):
        prefix = "We visit the park and play"
        for second, accepted in [
            (prefix + " football with our friends.", True),
            ("We leave the park and play football with our friends.", False),
            (prefix + " with the", False),
            (prefix + " with ten", False),
            (prefix + " chess", False),
        ]:
            with (
                self.subTest(second=second),
                patch.dict(
                    os.environ, VOXORA_OVERLAY_V2="1", VOXORA_CAPTION_APPEARANCE="{}"
                ),
                redirect_stdout(io.StringIO()) as transcript,
                redirect_stderr(io.StringIO()) as stats,
            ):
                panel = io.BytesIO()
                session = Mock(target="zh", context=False)
                session.recognize_live.side_effect = [
                    LiveRecognition("en", ((0, 2000, prefix),)),
                    LiveRecognition("en", ((0, 4000, second),)),
                ]
                session.translate_text.side_effect = [
                    "我们去公园，玩耍",
                    "和朋友们踢足球，所以",
                ]
                session.transcribe_pcm.return_value = [
                    Cue(0, 6400, "Actual source", "最终译文")
                ]
                render(
                    session,
                    windows(6400),
                    bilingual=True,
                    overlay=panel,
                    monitor=Monitor(),
                )
                events = list(map(json.loads, panel.getvalue().splitlines()))
                self.assertEqual(events[0]["source"], "We visit the park")
                self.assertEqual(events[0]["target"], "我们去公园")
                self.assertEqual(len(events), 3 if accepted else 2)
                if accepted:
                    self.assertEqual(events[1]["id"], events[0]["id"])
                    self.assertEqual(events[1]["target"], "我们去公园，和朋友们踢足球")
                    session.translate_text.assert_called_with(
                        "and play football with our friends"
                    )
                self.assertEqual(session.translate_text.call_count, 1 + int(accepted))
                self.assertEqual(
                    json.loads(transcript.getvalue())["target_text"], "最终译文"
                )
                record = json.loads(stats.getvalue().removeprefix("voxora-metrics: "))
                self.assertEqual(record["draft_updates"], 1 + int(accepted))
                self.assertGreaterEqual(record["longest_draft_gap_ms"], 0)
                self.assertNotIn("公园", stats.getvalue())

    def test_cancel_preview_on_silent_final_dropped_final_or_eof(self):
        preview, _, _, final = windows(6400)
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
                session.recognize_live.return_value = LiveRecognition(
                    "en", ((0, 2000, "The first part"),)
                )
                session.translate_text.return_value = "试译"
                session.transcribe_pcm.return_value = []
                panel = io.BytesIO()
                render(session, sequence, bilingual=False, overlay=panel)
                events = list(map(json.loads, panel.getvalue().splitlines()))
                self.assertEqual(
                    [(x["id"], x["phase"]) for x in events],
                    [(1, "draft"), (1, "cancel")],
                )

    def test_wait_for_complete_word_or_quantity(self):
        for text in (
            "We have 18...",
            "We have eighteen.",
            "On the 23rd",
            "We need a tele-",
            "We need a t**t",
            "We are looking for a b...",
            "Working on the",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    draft_source(LiveRecognition("en", ((0, 20, text),))), ""
                )
        self.assertEqual(
            draft_source(LiveRecognition("en", ((0, 20, "We have 18,000 books."),))),
            "We have 18,000 books",
        )
        self.assertEqual(draft_source(LiveRecognition("ja", ())), "")

    def test_retry_after_withholding_quantity_and_skip_same_language_mt(self):
        session = Mock(target="en")
        session.recognize_live.side_effect = [
            LiveRecognition("en", ((0, 2000, "I bought forty"),)),
            LiveRecognition("en", ((0, 3500, "I bought forty thousand shares"),)),
        ]
        session.transcribe_pcm.return_value = [Cue(0, 6400, "Complete", "Complete")]
        panel = io.BytesIO()
        with (
            patch.dict(
                os.environ, VOXORA_OVERLAY_V2="1", VOXORA_CAPTION_APPEARANCE="{}"
            ),
            redirect_stdout(io.StringIO()),
        ):
            render(session, windows(6400), bilingual=False, overlay=panel)
        events = list(map(json.loads, panel.getvalue().splitlines()))
        self.assertEqual(
            [(e["phase"], e["target"]) for e in events],
            [("draft", "I bought forty thousand shares"), ("final", "Complete")],
        )
        session.translate_text.assert_not_called()

    def test_only_reuse_recognition_for_identical_voice_boundary(self):
        _, probe, final = windows(2400)
        self.assertEqual(probe.ready_ms - probe.voice_end_ms, 64)
        recog = LiveRecognition("en", ((0, 2350, "Ready"),))
        for item, result, reuse in [
            (final, recog, True),
            (final._replace(timing=None), recog, True),
            (final._replace(reason="eof"), recog, False),
            (final._replace(voice_end_ms=final.voice_end_ms + 32), recog, False),
            (final._replace(offset_ms=8000, timing=None), recog, False),
            (final, LiveRecognition("en", ()), False),
        ]:
            with self.subTest(reason=item.reason, offset=item.offset_ms, reuse=reuse):
                session = Mock()
                session.recognize_live.return_value = result
                pending = list(transcribe(session, [probe, item]))
                self.assertNotIn("draft", session.recognize_live.call_args.kwargs)
                self.assertEqual(len(pending), 1)
                self.assertEqual(session.commit_live.called, reuse)
                self.assertEqual(session.transcribe_pcm.called, not reuse)
                if item.timing:
                    self.assertEqual(item.timing.reused, reuse)
                    self.assertGreater(item.timing.guard_ms, 0)
                if reuse:
                    self.assertIs(session.commit_live.call_args.args[0], recog)

    def test_shallow_dip_does_not_split_a_word_or_repeat_speculation(self):
        # Two six-frame dips. Weak speech probability stays above 0.18.
        data = (
            [1.0] * 100 + [0.25] * 6 + [1.0] * 10 + [0.25] * 6 + [1.0] * 10 + [0.0] * 12
        )
        stream = io.BytesIO(bytes([8]) * 1024 * len(data))
        probs = iter(data)
        pieces = list(phrases(stream, 45, lambda _: next(probs), long_preview=True))
        self.assertEqual(
            [e.reason for e in pieces], ["draft", "preview", "draft", "pause"]
        )
        self.assertNotEqual(pieces[1].voice_end_ms, pieces[-1].voice_end_ms)
        self.assertEqual(pieces[-1].voice_end_ms, 132 * 32)

    def test_keep_numbers_intact(self):
        self.assertEqual(
            leading_clause("About 1,200.75 units, more follows"), "About 1,200.75 units"
        )
        self.assertEqual(leading_clause("价格是 8.99 元。继续"), "价格是 8.99 元。")
