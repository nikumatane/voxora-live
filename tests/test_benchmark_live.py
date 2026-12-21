import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from tools.benchmark_live import Faster, cer, evaluate, paced_events
from voxora_live.speech import Phrase, phrases


def pcm(ms, level=500):
    return level.to_bytes(2, "little") * (16 * ms)


def windows(raw, mode):
    return list(
        phrases(
            io.BytesIO(raw),
            45,
            lambda data: float(any(data)),
            low_latency=True,
            preview=mode,
        )
    )


class LiveBench(unittest.TestCase):
    def test_previews_do_not_move_or_truncate_final_windows(self):
        raw = pcm(320) + pcm(192, 0) + pcm(256) + pcm(448, 0)
        for mode in ("guard", "broad"):
            result = windows(raw, mode)
            self.assertEqual(
                [p for p in result if p.reason != "preview"], windows(raw, "off")
            )
            first = result[0]
            self.assertEqual(first.reason, "preview")
            self.assertEqual(first.ready_ms, 320 + (160 if mode == "guard" else 64))
            self.assertEqual(first.pcm, raw[: first.ready_ms * 32])

    def test_guard_skips_overlap_and_short_gaps(self):
        raw = pcm(4992) + pcm(320) + pcm(256, 0)
        self.assertEqual(windows(raw, "guard"), windows(raw, "off"))
        self.assertEqual(len(windows(raw, "broad")), 3)
        raw = pcm(2048) + pcm(96, 0)
        self.assertEqual(windows(raw, "guard"), windows(raw, "off"))

    def test_resumed_speech_never_commits_a_stale_preview(self):
        session = Mock()
        initial = SimpleNamespace(fragments=(1,))
        complete = SimpleNamespace(fragments=(2,))
        session.recognize_live.side_effect = [initial, complete]
        session.commit_live.return_value = [SimpleNamespace(source_text="今日")]
        raw = pcm(320) + pcm(192, 0) + pcm(256) + pcm(448, 0)
        rows, attempts, text = evaluate(session, windows(raw, "guard"))
        self.assertEqual([a["used"] for a in attempts], [False, True])
        self.assertEqual(text, "今日")
        self.assertTrue(rows[0]["reused"])
        session.commit_live.assert_called_once_with(complete)

    def test_empty_or_unconfirmed_proposal_requires_full_decode(self):
        for reason, fragments in [("pause", ()), ("eof", (1,)), ("len", (1,))]:
            session = Mock()
            session.recognize_live.side_effect = [
                SimpleNamespace(fragments=fragments),
                "confirmed",
            ]
            session.commit_live.return_value = []
            rows, attempts, text = evaluate(
                session,
                [
                    Phrase(0, pcm(100), 100, 90, "preview"),
                    Phrase(0, pcm(200), 200, 90, reason),
                ],
            )
            self.assertFalse(attempts[0]["used"])
            self.assertIsNone(rows[0]["delay_ms"])
            self.assertEqual(text, "")
            session.commit_live.assert_called_once_with("confirmed")

    def test_reader_failure_reaches_consumer(self):
        def failed():
            yield Phrase(0, pcm(100), 100, 90, "pause")
            raise ValueError("bad audio")

        with self.assertRaisesRegex(ValueError, "bad audio"):
            list(paced_events(failed()))

    def test_japanese_character_error_rate(self):
        self.assertEqual(cer("中３です。", "中3です"), 0)
        self.assertEqual(cer("中３です。", "13です"), 25)
        self.assertEqual(cer("中３です。", ""), 100)
        self.assertEqual(cer("中３です。", "中３です、中３です"), 100)
        with self.assertRaises(ValueError):
            cer("。", "")


class SearchTests(unittest.TestCase):
    def test_beam_once_keeps_the_requested_search_width(self):
        engine = Faster.__new__(Faster)
        engine.search = "beam-once"
        engine.model = Mock()
        engine.transcribe(b"sample", beam_size=3, word_timestamps=False)
        engine.model.transcribe.assert_called_once_with(
            b"sample", beam_size=3, word_timestamps=False, temperature=0.0
        )
