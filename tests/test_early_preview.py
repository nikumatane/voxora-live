"""Test the production preview protocol without an audio device."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import Mock, patch

from voxora_core import LiveRecognition, Pipeline

from voxora_live.cli import render
from voxora_live.preview import SPECULATIVE, early_source
from voxora_live.speech import phrases
from voxora_live.timing import Monitor


def windows(early=True):
    stream = io.BytesIO(b"\x00\x20" * (6400 * 16) + bytes(800 * 32))
    return list(
        phrases(
            stream,
            45,
            lambda frame: float(any(frame)),
            timed=True,
            long_preview=True,
            early_preview=early,
        )
    )


def en(text):
    return LiveRecognition("en", ((0, 6400, text),))


class EarlyPreview(TestCase):
    def test_only_add_speculative_windows_and_keep_identical_boundary(self):
        items = windows()
        self.assertEqual(
            [v.ready_ms for v in items if v.reason in ("early", "grow", "refine")],
            [1312, 2944, 4864],
        )
        self.assertTrue(all(v.reason in SPECULATIVE for v in items[:-1]))
        self.assertEqual(
            items[-1]._replace(timing=None), windows(False)[-1]._replace(timing=None)
        )

    def test_no_early_quantity_fragment_or_other_language(self):
        for text in (
            "We only have 18",
            "I can see four",
            "Go to the sto-",
            "There is an...",
            "a little more",
        ):
            self.assertFalse(early_source(en(text)))
        self.assertEqual(
            early_source(LiveRecognition("ja", ((0, 1000, "日本語"),))), ""
        )
        self.assertEqual(early_source(en("We need to talk about")), "We need to talk")

    def run_preview(self, items, readings, translations):
        session = Pipeline.from_engines(
            None, None, source="auto", target="zh", context=True
        )
        session.recognize_live = Mock(side_effect=[en(s) for s in readings])
        session.translate_text = Mock(side_effect=translations)
        panel, records, stats = io.BytesIO(), io.StringIO(), io.StringIO()
        with (
            patch.dict(
                os.environ, VOXORA_OVERLAY_V2="1", VOXORA_CAPTION_APPEARANCE="{}"
            ),
            redirect_stdout(records),
            redirect_stderr(stats),
        ):
            render(session, items, bilingual=True, overlay=panel, monitor=Monitor())
        events = list(map(json.loads, panel.getvalue().splitlines()))
        self.assertEqual(
            json.loads(records.getvalue())["target_text"], events[-1]["target"]
        )
        self.assertEqual(events[-1]["phase"], "final")
        self.assertTrue(all(e["id"] == 1 for e in events))
        self.assertEqual(session._previous[2], readings[-1])
        metric = json.loads(stats.getvalue().removeprefix("voxora-metrics: "))
        self.assertNotIn(readings[0], stats.getvalue())
        self.assertEqual(metric["draft_updates"], len(events) - 1)
        return [e["target"] for e in events], metric

    def test_recheck_shortened_lead_and_withhold_rewritten_translation(self):
        a = "We need to talk about"
        b = a + " funding"
        for new in ["我们需要讨论资金", "资金是我们要谈的"]:
            events, metric = self.run_preview(
                [windows()[i] for i in [0, 1, -1]],
                [a, b, b + "."],
                ["我们需要讨论", new, "我们要谈谈资金。"],
            )
            self.assertTrue(metric["early_draft"])
            self.assertEqual(len(events), 3 if new.startswith("我们") else 2)

    def test_extension_keeps_the_first_clause_and_only_refines_the_tail(self):
        a = "We walked to school"
        b = a + " and met our friends"
        c = b + " from last year"
        events, _ = self.run_preview(
            windows(),
            [a, b, c, c + "."],
            [
                "我们走到学校。",
                "见到了朋友",
                "见到了去年认识的朋友",
                "我们步行去学校，遇到了去年的朋友。",
            ],
        )
        self.assertEqual(
            events[:-1],
            [
                "我们走到学校",
                "我们走到学校，见到了朋友",
                "我们走到学校，见到了去年认识的朋友",
            ],
        )

    def test_stream_publishes_only_stable_boundaries_and_counts_each_write(self):
        a = "We walked to school"
        b = a + " through the park and stopped for lunch."

        def translate(source, previous="", *, on_update=None):
            if source == a:
                return "我们走到学校。"
            for token in (
                "我们走到",
                "我们走到学校，先买了18，",
                "我们从公园出发，穿过了小路，",
                "我们走到学校，途中穿过公园，",
                "我们走到学校，途中穿过公园，然后去吃午饭，",
            ):
                on_update(token)
            return "我们走到学校，途中穿过公园，又去吃了午饭。"

        with patch(
            "voxora_live.preview.monotonic_ns",
            side_effect=[0, 1, 2, 3, 4, 5, 6] + [300_000_000] * 12,
        ):
            events, metric = self.run_preview(
                [windows()[0], windows()[-1]], [a, b], translate
            )
        self.assertEqual(events[:-1], ["我们走到学校", "我们走到学校，途中穿过公园"])
        self.assertEqual(metric["streamed_updates"], 1)
