import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from voxora_core import Cue, LiveRecognition

from voxora_live.progressive import progressive
from voxora_live.qwen import QwenASR
from voxora_live.speech import phrases


def speech(ms):
    return list(
        phrases(
            io.BytesIO(b"\x00\x10" * (16 * ms)),
            45,
            lambda _: 0.8,
            low_latency=True,
            adaptive=True,
            dynamic=True,
            overlap_ms=0,
        )
    )


class QwenTests(unittest.TestCase):
    def test_uses_local_session_with_whole_window_timing(self):
        adapter = QwenASR.__new__(QwenASR)
        adapter.engine = Mock()
        adapter.engine.transcribe.return_value = SimpleNamespace(text="  你好  ")
        samples = np.zeros(8000)
        options = {"vad_filter": False, "word_timestamps": False, "language": "zh"}
        chunks, info = adapter.transcribe(samples, **options)
        adapter.engine.transcribe.assert_not_called()
        chunks = list(chunks)
        self.assertEqual(info.language, "zh")
        self.assertEqual((chunks[0].text, chunks[0].end), ("你好", 0.5))
        adapter.engine.transcribe.assert_called_once_with(samples, language="Chinese")
        for kw in [
            {"language": None},
            {"vad_filter": True},
            {"word_timestamps": True},
        ]:
            with self.assertRaisesRegex(ValueError, "known language"):
                adapter.transcribe(samples, **(options | kw))
        adapter.engine.transcribe.return_value.text = " "
        self.assertEqual(list(adapter.transcribe(samples, **options)[0]), [])

    def test_dynamic_probe_uses_only_arrived_audio_and_no_overlap(self):
        items = speech(8000)
        self.assertEqual([x.ready_ms for x in items[:4]], [768, 1280, 2112, 4992])
        self.assertEqual(items[4].offset_ms, 4992)
        for x in items:
            self.assertEqual(len(x.pcm), (x.ready_ms - x.offset_ms) * 32)

    def test_retry_only_on_unstable_text(self):
        for stable in (True, False):
            session = Mock()
            session.recognize_live.side_effect = [
                LiveRecognition("zh", ((0, 10, text),))
                for text in ("早上", "晚上", "今晚", "再见")
            ]
            session.preview_live.side_effect = [
                [Cue(0, 20, "", "Good morning" if stable else "Earlier")],
                [Cue(0, 20, "", "Good evening")],
                [Cue(0, 20, "", "Not today")],
            ]
            session.commit_live.return_value = [Cue(0, 100, "", "Confirmed")]
            out = []
            (row,) = progressive(
                session, speech(3000), lambda *r, out=out: out.append(r), dynamic=True
            )
            self.assertEqual(session.preview_live.call_count, 2 if stable else 3)
            self.assertEqual(
                out,
                [
                    (1, "draft", "Good" if stable else "Not today"),
                    (1, "final", "Confirmed"),
                ],
            )
            session.commit_live.assert_called_once()
            self.assertNotIn("item", row)
            self.assertNotIn("source_text", row)

    def test_dropped_final_cannot_leave_a_draft_over_the_next_window(self):
        session = Mock()
        session.recognize_live.return_value = LiveRecognition("zh", ((0, 100, "天气"),))
        session.preview_live.side_effect = [
            [Cue(0, 100, "", "Good morning")],
            [Cue(0, 100, "", "Good news")],
        ]

        def confirmed(rec, *, on_update):
            on_update("Good")
            yield Cue(3000, 5000, "", "Good evening")

        session.commit_live.side_effect = confirmed
        group = speech(3000)
        stream = [
            *group[:2],
            group[-1]._replace(offset_ms=3000, ready_ms=6000, voice_end_ms=6000),
        ]
        out = []
        (row,) = progressive(
            session,
            stream,
            lambda *r: out.append(r),
            dynamic=True,
            clock=iter(range(100)).__next__,
        )
        self.assertEqual(
            out,
            [
                (1, "draft", "Good"),
                (1, "clear", ""),
                (2, "partial", "Good"),
                (2, "final", "Good evening"),
            ],
        )
        self.assertEqual(row["draft_mt_ms"], 0)
        self.assertEqual(row["asr_ms"], 1000)

    def test_longer_windows_wait_for_reply_without_changing_fast_limits(self):
        raw = b"\0\x10" * (16 * 8100)
        events = list(
            phrases(
                io.BytesIO(raw),
                45,
                lambda _: 0.8,
                low_latency=True,
                longer=True,
                overlap_ms=0,
            )
        )
        self.assertEqual([x.ready_ms for x in events], [6400, 8100])
        self.assertEqual(b"".join(x.pcm for x in events), raw)

    def test_earlier_probes_need_source_and_translation_agreement(self):
        events = list(
            phrases(
                io.BytesIO(b"\x00\x10" * (16 * 3000)),
                45,
                lambda _: 0.9,
                low_latency=True,
                confirmed=True,
                overlap_ms=0,
            )
        )
        self.assertEqual([x.ready_ms for x in events], [544, 960, 1568, 3000])
        for sources, targets, when in [
            (("memory", "memory size", "unused"), ("内存。", "内存容量", "unused"), 2),
            (("array", "memory", "memory size"), ("内存", "内存", "内存容量"), 3),
            (
                ("memory", "memory size", "memory size is"),
                ("存储", "内存", "内存大小"),
                3,
            ),
            (("first", "second", "third"), ("内存", "内存", "内存"), None),
        ]:
            with self.subTest(sources=sources, targets=targets):
                session = Mock()
                session.recognize_live.side_effect = [
                    LiveRecognition("en", ((0, 500, s),)) for s in (*sources, "end")
                ]
                session.preview_live.side_effect = [
                    [Cue(0, 500, "", s)] for s in targets
                ]
                session.commit_live.return_value = [Cue(0, 3000, "", "正式译文")]
                shown = []

                def publish(i, kind, text, shown=shown, session=session):
                    shown.append((kind, text, session.preview_live.call_count))

                list(progressive(session, events, publish, confirmed=True))
                self.assertEqual(shown[:-1], [("draft", "内存", when)] if when else [])
                self.assertEqual(shown[-1], ("final", "正式译文", when or 3))
