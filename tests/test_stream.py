import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from threading import Event
from types import SimpleNamespace

from voxora_live.cli import render
from voxora_live.stream import latest, segments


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
                (840, pcm(160) + first + pcm(400)),
                (2440, pcm(160) + second),
            ],
        )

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
            yield (1000, b"")
            start.wait(timeout=2)
            for index in (2000, 3000, 4000):
                yield (index, b"")
            done.set()

        log = io.StringIO()
        with redirect_stderr(log):
            stream = latest(produce())
            self.assertEqual(next(stream)[0], 1000)
            start.set()
            self.assertTrue(done.wait(timeout=2))
            self.assertEqual([t for t, _ in stream], [3000, 4000])
        self.assertIn("2000 ms", log.getvalue())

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
        self.assertEqual(panel.getvalue().decode(), "Good morning.  ·  早上好。\n")


if __name__ == "__main__":
    unittest.main()
