"""Standard Whisper can revise the last English caption without replaying audio."""

import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from time import monotonic_ns
from unittest.mock import Mock, patch

from voxora_core import LiveRecognition, Pipeline

from voxora_live.cli import render
from voxora_live.continuation import CaptionRevision
from voxora_live.overlay import draft_source
from voxora_live.speech import Phrase
from voxora_live.timing import BatchTiming, Monitor


def phrase(start, reason="pause"):
    return Phrase(
        start - 160,
        bytes(1200 * 32),
        start + 1040,
        start + 800,
        reason,
        BatchTiming(monotonic_ns(), 0),
        start,
    )


def words(start, text, language="en"):
    return LiveRecognition(language, ((start, start + 780, text),))


class RevisionTests(unittest.TestCase):
    def test_only_a_close_continuation_revises_the_previous_caption(self):
        a = words(0, "We left because...")
        b = words(1400, "the meeting was about")
        c = words(2600, "last year's budget.")
        rev = CaptionRevision()
        self.assertEqual(rev.apply(phrase(0), a), a)
        self.assertEqual(
            rev.apply(phrase(1400), b),
            LiveRecognition(
                "en", ((0, 2180, "We left because the meeting was about"),)
            ),
        )
        self.assertTrue(rev.joined)
        self.assertEqual(rev.apply(phrase(2600), c), c)
        self.assertFalse(rev.joined)

    def test_replies_completed_sentences_dates_gaps_and_language_switches(self):
        for left, right in [
            (words(0, "Should we go?"), words(1100, "Yes.")),
            (words(0, "I was looking for"), words(1100, "No, wait!")),
            (words(0, "I was looking for"), words(1100, "Are you sure?")),
            (words(0, "I joined in 2018."), words(1100, "In 2019 things changed.")),
            (words(0, "I moved to Toronto"), words(1100, "The winter was cold.")),
            (words(0, "We love to swim."), words(1100, "The lake is lovely.")),
            (words(0, "I know what you are talking about."), words(1100, "It works.")),
            (words(0, "It sounds kind of exciting."), words(1100, "It looks fun.")),
            (words(0, "I was looking for"), words(1900, "an answer.")),
            (words(0, "I was looking for"), words(1100, "新しい本です。", "ja")),
            (words(0, "I was looking for"), LiveRecognition("en", ())),
            (
                LiveRecognition(
                    "en", ((0, 300, "Hi."), (300, 780, "I was looking for"))
                ),
                words(1100, "an answer."),
            ),
        ]:
            with self.subTest(left=left, right=right):
                rev = CaptionRevision()
                rev.apply(phrase(0), left)
                onset = right.fragments[0][0] if right.fragments else 1100
                self.assertEqual(rev.apply(phrase(onset), right), right)
                self.assertFalse(rev.joined)

    def test_object_after_ellipsis_and_repeated_auxiliary_on_forced_cut(self):
        rev = CaptionRevision()
        rev.apply(phrase(0), words(0, "We wanted to buy..."))
        self.assertTrue(rev.adjacent(phrase(1600)))
        self.assertFalse(rev.adjacent(phrase(1760)))  # pre-roll is not speech
        self.assertEqual(
            rev.apply(phrase(1600), words(1600, "a new car.")).fragments[0][2],
            "We wanted to buy a new car.",
        )
        rev.apply(phrase(3000, "len"), words(3000, "I know you're"))
        self.assertEqual(
            rev.apply(phrase(3800), words(3800, "You're still working.")).fragments[0][
                2
            ],
            "I know you're still working.",
        )

    def test_incomplete_article_and_limit_for_two_long_windows(self):
        rev = CaptionRevision()
        rev.apply(phrase(0), words(0, "I went to the..."))
        self.assertEqual(
            rev.apply(phrase(1200), words(1200, "library.")).fragments[0][2],
            "I went to the library.",
        )
        rev.apply(
            phrase(0)._replace(voice_end_ms=5600),
            words(0, "They took a train instead of..."),
        )
        draft = phrase(6240, "draft")
        self.assertIsNotNone(rev.combine(draft, 8352, "driving a car"))
        final = LiveRecognition(
            "en", ((6240, 13920, "driving a car all the way to the coast."),)
        )
        self.assertEqual(rev.apply(phrase(6240), final), final)
        self.assertFalse(rev.joined)

    def test_overlay_transcript_and_context_follow_one_correction(self):
        session = Pipeline.from_engines(None, None, context=True)
        session.recognize_live = Mock(
            side_effect=[
                words(0, "We walked instead of..."),
                words(1200, "driving a car"),
                words(1200, "driving home."),
                words(2400, "We arrived late."),
            ]
        )
        session.translate_text = Mock(
            side_effect=[
                "我们步行而非……",
                "我们步行，没开车",
                "我们步行回家，没开车。",
                "我们迟到了。",
            ]
        )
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
                [
                    phrase(0),
                    phrase(1200, "draft"),
                    phrase(1200, "preview"),
                    phrase(1200),
                    phrase(2400),
                ],
                overlay=panel,
                bilingual=True,
                monitor=Monitor(),
            )
        merged = "We walked instead of driving home."
        self.assertEqual(session.recognize_live.call_count, 4)
        self.assertEqual(
            [c.args for c in session.translate_text.call_args_list],
            [
                ("We walked instead of...", ""),
                ("We walked instead of driving a car",),
                (merged, ""),
                ("We arrived late.", merged),
            ],
        )
        events = [json.loads(line) for line in panel.getvalue().splitlines()]
        self.assertEqual([e["id"] for e in events], [1, 1, 1, 3])
        self.assertEqual(events[1]["phase"], "draft")
        self.assertEqual(events[2]["source"], merged)
        records = [json.loads(line) for line in transcript.getvalue().splitlines()]
        self.assertEqual(
            [r.get("replace_previous") for r in records], [None, True, None]
        )
        self.assertEqual((records[1]["start_ms"], records[1]["end_ms"]), (0, 1980))
        metrics = [
            json.loads(line.removeprefix("voxora-metrics: "))
            for line in stats.getvalue().splitlines()
        ]
        self.assertEqual([m["joined"] for m in metrics], [False, True, False])
        self.assertTrue(metrics[1]["guard_reused"])
        self.assertNotIn("driving", stats.getvalue())

    def test_discard_partial_noun_but_keep_completed_opening(self):
        self.assertEqual(draft_source(words(0, "Please take the tele...")), "")
        self.assertEqual(
            draft_source(words(0, "Go back home, please take the tele...")),
            "Go back home",
        )
