import io
import unittest
from unittest.mock import Mock

from voxora_core import Cue, LiveRecognition

from tools.context_worker import dispatch
from voxora_live.progressive import progressive
from voxora_live.review import ReviewAudio, ReviewBlock
from voxora_live.speech import Phrase, phrases


def pcm(ms, value=500):
    return value.to_bytes(2, "little") * (16 * ms)


def windows(reader):
    return phrases(
        reader,
        45,
        lambda block: 0.9 if any(block) else 0.0,
        low_latency=True,
        overlap_ms=320,
        preview="guard",
        draft=True,
        agreement=True,
        flush_idle=True,
    )


def blocks(raw):
    reader = ReviewAudio(io.BytesIO(raw), 6400)
    return [e for e in reader.attach(windows(reader)) if isinstance(e, ReviewBlock)]


class ReviewTests(unittest.TestCase):
    def test_due_only_after_final_and_tail_flushed_once(self):
        raw = pcm(12000)
        reader = ReviewAudio(io.BytesIO(raw), 6400)
        events = list(reader.attach(windows(reader)))
        self.assertEqual(
            [x.reason for x in events],
            [
                "probe",
                "draft",
                "len",
                "probe",
                "draft",
                "len",
                "review",
                "probe",
                "draft",
                "eof",
                "review",
            ],
        )
        first, second = blocks(raw)
        self.assertEqual(
            (first.first, first.last, second.first, second.last), (1, 2, 3, 3)
        )
        self.assertEqual(first.end_ms, second.start_ms)
        self.assertEqual(first.pcm + second.pcm, raw)
        self.assertEqual(events[0].ready_ms, 896)
        self.assertEqual(events[1].ready_ms, 1600)

    def test_question_and_reply_survive_a_thinking_pause(self):
        raw = pcm(4992) + pcm(3360, 0) + pcm(4608)
        (group,) = blocks(raw)
        self.assertEqual((group.first, group.last), (1, 2))
        self.assertEqual(group.pcm, raw)

    def test_idle_flush_in_a_continuing_stream(self):
        reader = ReviewAudio(io.BytesIO(pcm(1024) + pcm(30016, 0) + pcm(512)), 6400)
        groups = (
            e for e in reader.attach(windows(reader)) if isinstance(e, ReviewBlock)
        )
        a = next(groups)
        self.assertLess(reader.cursor // 32, 7100)
        b = next(groups)
        self.assertEqual((a.first, a.last, b.first, b.last), (1, 1, 2, 2))
        self.assertEqual(a.pcm, pcm(1024) + pcm(448, 0))
        self.assertEqual(b.pcm, pcm(320, 0) + pcm(512))
        self.assertEqual(list(groups), [])

    def test_silence_and_short_speech_cannot_create_drafts(self):
        self.assertEqual(blocks(pcm(50000, 0)), [])
        (group,) = blocks(pcm(256))
        self.assertEqual(group.pcm, pcm(256))

    def test_only_independent_prefix_is_published_without_retraction(self):
        pipe = Mock()
        pipe.recognize_live.return_value = LiveRecognition("en", ((0, 100, "source"),))
        pipe.preview_live.side_effect = [
            [Cue(0, 500, "x", "今天天气不错")],
            [Cue(0, 900, "x", "今天天气很好")],
        ]

        def final(_recognition, *, on_update):
            on_update("今天")
            on_update("今天天气")
            on_update("今天天气很好")
            yield Cue(0, 1300, "source", "今天天气很好。")

        pipe.commit_live.side_effect = final
        events = [
            Phrase(0, pcm(t), t, t, kind)
            for kind, t in (("probe", 896), ("draft", 1600), ("pause", 2500))
        ]
        updates = []
        rows = list(
            progressive(
                pipe,
                events,
                lambda *x: updates.append(x),
                agreement=True,
                clock=iter(range(50)).__next__,
            )
        )
        self.assertEqual(
            updates,
            [
                (1, "draft", "今天天气"),
                (1, "partial", "今天天气很好"),
                (1, "final", "今天天气很好。"),
            ],
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(pipe.commit_live.call_count, 1)

    def test_missing_probe_or_resumed_speech_cannot_borrow_previous_window(self):
        pipe = Mock()
        pipe.preview_live.return_value = [Cue(0, 500, "a", "不确定")]
        pipe.commit_live.return_value = []
        items = [
            Phrase(0, pcm(896), 896, 896, "probe"),
            Phrase(0, pcm(960), 960, 960, "pause"),
            Phrase(960, pcm(1600), 2560, 2560, "draft"),
            Phrase(960, pcm(1800), 2760, 2760, "eof"),
        ]
        updates = []
        rows = list(
            progressive(pipe, items, lambda *x: updates.append(x), agreement=True)
        )
        self.assertEqual(updates, [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(pipe.preview_live.call_count, 1)

    def test_dispatch_follows_the_final_and_propagates_worker_errors_at_eof(self):
        pool = Mock()
        pool.submit.return_value.result.side_effect = RuntimeError("decode error")
        group = ReviewBlock(1, 1, 0, 512, pcm(512))
        final = Phrase(0, pcm(512), 512, 512, "eof")
        jobs = dispatch([final, group], pool, 0, True)
        self.assertIs(next(jobs), final)
        pool.submit.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "decode error"):
            next(jobs)
        self.assertEqual(pool.submit.call_args.args[1:], (group, 0, True))

    def test_dispatch_rejects_backlog_before_submitting_a_third_job(self):
        pool = Mock()
        pool.submit.return_value.done.return_value = False
        groups = blocks(pcm(30000))
        with self.assertRaisesRegex(RuntimeError, "review overrun"):
            list(dispatch(groups, pool, 0, False))
        self.assertEqual(pool.submit.call_count, 2)

    def test_review_terms_optional_local_and_bounded(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from tools.context_worker import read_terms

        self.assertEqual(read_terms(None), "")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "vocabulary.txt"
            path.write_text("デバイス\n  Android\tLinux\n", encoding="utf-8")
            self.assertEqual(read_terms(path), "デバイス Android Linux")
            for invalid in (" \n", "字" * 513):
                path.write_text(invalid, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "ASR terms"):
                    read_terms(path)
