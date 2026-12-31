import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from voxora_core import Cue, LiveRecognition

from voxora_live.continuation import extend, unfinished
from voxora_live.desktop_preview import render
from voxora_live.progressive import progressive
from voxora_live.speech import Phrase


def window(start, *, reason="pause", onset=None):
    return Phrase(
        start,
        b"\x00\x20" * 16000,
        start + 1000,
        start + 800,
        reason,
        voice_start_ms=start if onset is None else onset,
    )


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.engine = Mock(source="en", context=True)
        self.engine.recognize_live.side_effect = [
            LiveRecognition("en", ((0, 1000, "We should talk about."),)),
            LiveRecognition("en", ((0, 2000, "We should talk about tomorrow."),)),
            LiveRecognition("en", ((2000, 3000, "All right!"),)),
        ]
        self.engine.commit_live.side_effect = [
            [Cue(0, 1000, "", "我们应该谈谈")],
            [Cue(0, 2000, "", "我们应该谈谈明天。")],
            [Cue(2000, 3000, "", "好！")],
        ]
        self.pair = [window(0), window(1000)]

    def test_open_english_phrases_are_not_arbitrary_short_replies(self):
        for text in [
            "We'll start by considering.",
            "The price was eight.",
            "Total revenue was fifteen.",
            "We shipped 72.",
            "Listen to the",
        ]:
            self.assertTrue(unfinished(text))
        for text in [
            "Good morning.",
            "Was it eight?",
            "The meeting ended.",
            "Yes!",
            "It's 2019.",
            "It was two thousand nineteen.",
            "Two.",
        ]:
            self.assertFalse(unfinished(text))

    def test_join_preserves_media_clock_and_respects_gaps_drops_and_overlap(self):
        prev, item = self.pair
        self.assertEqual(
            extend(prev, window(1050)), (0, prev.pcm + bytes(50 * 32) + item.pcm)
        )
        for next_item in [window(1000, onset=1313), window(2000), window(960)]:
            self.assertEqual(
                extend(prev, next_item), (next_item.offset_ms, next_item.pcm)
            )
        self.assertEqual(extend(window(0, reason="len"), item)[0], item.offset_ms)

    def test_overlay_and_history_revise_in_place_then_advance(self):
        output, panel = io.StringIO(), io.BytesIO()
        with (
            patch.dict(os.environ, VOXORA_OVERLAY_V2="1"),
            patch(
                "voxora_live.desktop_preview.phrases",
                return_value=iter([*self.pair, window(2000)]),
            ),
            patch("voxora_live.desktop_preview.SileroVAD"),
            patch(
                "voxora_live.desktop_preview.latest",
                side_effect=lambda items, **kw: items,
            ),
            redirect_stdout(output),
        ):
            render(self.engine, None, 45, monitor=None, bilingual=True, overlay=panel)
        data = [json.loads(row) for row in output.getvalue().splitlines()]
        self.assertEqual([x["start_ms"] for x in data], [0, 0, 2000])
        self.assertEqual([x.get("replace_previous") for x in data], [None, True, None])
        lines = [json.loads(line) for line in panel.getvalue().splitlines()]
        self.assertEqual([x["id"] for x in lines], [1, 1, 3])
        self.assertEqual(lines[1]["source"], "We should talk about tomorrow.")
        self.assertEqual(lines[1]["target"], "我们应该谈谈明天。")
        self.assertEqual(
            len(self.engine.recognize_live.call_args_list[1].args[0]), 64000
        )

    def test_translation_restart_does_not_erase_the_preceding_sentence(self):
        def commit(recognition, *, on_update):
            if recognition.fragments[0][1] == 1000:
                return [Cue(0, 1000, "", "我们应该谈谈")]
            on_update("我们")
            on_update("我们应该谈谈明天")
            return [Cue(0, 2000, "", "我们应该谈谈明天。")]

        self.engine.commit_live.side_effect = commit
        events = []
        list(
            progressive(
                self.engine, self.pair, lambda *x: events.append(x), reconnect=True
            )
        )
        self.assertEqual([x[1] for x in events], ["final", "revision", "final"])
        self.assertEqual(events[1][2], "我们应该谈谈明天")

    def test_no_carry_after_final_or_disabled_inference(self):
        rows = list(progressive(self.engine, self.pair, lambda *x: None, details=True))
        self.assertEqual([r["joined"] for r in rows], [False, False])
        self.assertEqual(
            len(self.engine.recognize_live.call_args_list[1].args[0]), 32000
        )
