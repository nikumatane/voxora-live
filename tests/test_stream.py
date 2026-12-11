import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from threading import Event
from types import SimpleNamespace

from voxora_live.cli import render
from voxora_live.speech import Phrase, transcribe
from voxora_live.stream import latest, segments, speech_level


def pcm(ms, value=0):
    return value.to_bytes(2, "little", signed=True) * (16 * ms)


class SegmentTests(unittest.TestCase):
    def split(self, raw):
        return list(segments(io.BytesIO(raw), 180))

    def test_silence(self):
        self.assertEqual(self.split(pcm(3000, 179)), [])

    def test_offsets_pre_roll_and_incomplete_final_frame(self):
        first = pcm(700, 500)
        second = pcm(251, -500)
        result = self.split(pcm(1000) + first + pcm(900) + second)
        self.assertEqual(
            result,
            [
                (600, pcm(400) + first + pcm(400)),
                (2200, pcm(400) + second),
            ],
        )

    def test_soft_onset_and_five_second_speech_budget(self):
        beginning = pcm(60, 100) + pcm(240)
        voice = pcm(5000, 300)
        self.assertEqual(
            self.split(pcm(700) + beginning + voice),
            [(600, pcm(100) + beginning + voice)],
        )

    def test_gain_is_bounded_and_preserves_loud_peaks(self):
        self.assertEqual(speech_level(pcm(10, -500)), pcm(10, -6000))
        self.assertEqual(speech_level(pcm(10, 4096)), pcm(10, 8192))
        for peak in [0, -32768, 16000]:
            self.assertEqual(speech_level(pcm(10, peak)), pcm(10, peak))

    def test_long_speech_is_bounded_without_duplication(self):
        raw = pcm(10200, 12000)
        result = self.split(raw)
        self.assertEqual([offset for offset, _ in result], [0, 5000, 10000])
        self.assertEqual(b"".join(data for _, data in result), raw)

    def test_short_pause_keeps_utterance_together(self):
        raw = pcm(120, 500) + pcm(380) + pcm(500, 500)
        self.assertEqual(self.split(raw), [(0, raw)])

    def test_incomplete_sample(self):
        with self.assertRaisesRegex(ValueError, "16-bit"):
            self.split(b"x")

    def test_live_backlog_preserves_original_clock(self):
        start = Event()
        done = Event()

        def produce():
            yield Phrase(1000, pcm(1000), 2000, 2000, "len")
            start.wait(timeout=2)
            for index in (2000, 3000, 4000):
                yield Phrase(index - 100, pcm(1100), index + 1000, index + 1000, "len")
            done.set()

        log = io.StringIO()
        model = SimpleNamespace(transcribe_pcm=lambda *a, **kw: [])
        with redirect_stderr(log):
            stream = transcribe(model, latest(produce()))
            self.assertEqual(next(stream)[0].offset_ms, 1000)
            start.set()
            self.assertTrue(done.wait(timeout=2))
            self.assertEqual(
                [(p.offset_ms, overlap) for p, overlap, _ in stream],
                [(2900, 0), (3900, 100)],
            )
        self.assertIn("1900 ms", log.getvalue())

    def test_capture_error_propagates(self):
        with self.assertRaisesRegex(ValueError, "16-bit"):
            list(latest(segments(io.BytesIO(b"x"), 180)))


class TextTests(unittest.TestCase):
    def test_bilingual_output(self):
        class Model:
            def transcribe_pcm(self, audio, offset_ms):
                yield SimpleNamespace(
                    start_ms=offset_ms,
                    end_ms=offset_ms + len(audio) // 32,
                    source_text="Good morning.",
                    target_text="早上好。",
                )

        output, panel = io.StringIO(), io.BytesIO()
        with redirect_stdout(output):
            render(Model(), [(3400, pcm(120))], bilingual=True, overlay=panel)
        self.assertEqual(
            json.loads(output.getvalue()),
            {
                "start_ms": 3400,
                "end_ms": 3520,
                "source_text": "Good morning.",
                "target_text": "早上好。",
            },
        )
        self.assertEqual(panel.getvalue().decode(), "Good morning.\u2028早上好。\n")


if __name__ == "__main__":
    unittest.main()
