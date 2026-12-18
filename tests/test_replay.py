import io
import json
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from voxora_live.replay import PacedWave, measure, voice_end


class Replay(unittest.TestCase):
    def test_latency_reference_excludes_trailing_quiet(self):
        phrase = bytes(32 * 160) + b"\x00\x10" * 16000 + bytes(32 * 400)
        self.assertEqual(voice_end(phrase, 180), 1160)
        self.assertEqual(voice_end(phrase[: 32 * 1111], 180), 1111)

    def test_wrong_format(self):
        with io.BytesIO() as data:
            with wave.open(data, "wb") as out:
                out.setparams((2, 2, 44100, 0, "NONE", ""))
            data.seek(0)
            with wave.open(data, "rb") as wav, self.assertRaises(ValueError):
                PacedWave(wav)

    def test_missing_cue_is_not_counted_as_translation(self):
        reader = io.BytesIO(b"\x00\x10" * 16000)
        reader.start = 0
        capture = io.StringIO()
        with (
            patch("voxora_live.replay.time.monotonic", return_value=2),
            redirect_stdout(capture),
            self.assertRaisesRegex(ValueError, "no subtitles"),
        ):
            measure(
                SimpleNamespace(transcribe_pcm=lambda *_: []), reader, 180, vad="rms"
            )
        self.assertIsNone(json.loads(capture.getvalue())["delay_ms"])

    def test_stage_totals_in_replay_do_not_include_formatting(self):
        reader = io.BytesIO(b"\x00\x10" * (32 * 512))
        reader.start = 0
        capture = io.StringIO()
        with (
            patch("voxora_live.speech.SileroVAD", return_value=lambda _: 0.9),
            patch("voxora_live.replay.time.monotonic", return_value=1.2),
            redirect_stdout(capture),
            redirect_stderr(io.StringIO()),
        ):
            measure(
                SimpleNamespace(transcribe_pcm=lambda *a, **kw: [1, 2]),
                reader,
                180,
                timed=True,
            )
        row = json.loads(capture.getvalue())
        self.assertEqual(row["delay_ms"], 176)
        self.assertEqual(row["output_ms"], 0)
        self.assertEqual(row["cues"], 2)
        self.assertLessEqual(row["first_ms"], row["total_ms"])
        self.assertGreaterEqual(row["wait_ms"], 0)

    def test_silero_measures_from_last_voice_not_music(self):
        reader = io.BytesIO(b"\x00\x10" * (32 * 512))
        reader.start = 0
        scores = iter([0.9] * 12 + [0.1] * 20)
        capture = io.StringIO()
        with (
            patch("voxora_live.speech.SileroVAD", return_value=lambda _: next(scores)),
            patch("voxora_live.replay.time.monotonic", return_value=1.2),
            redirect_stdout(capture),
            self.assertRaisesRegex(ValueError, "no subtitles"),
        ):
            measure(SimpleNamespace(transcribe_pcm=lambda *a, **kw: []), reader, 180)
        row = json.loads(capture.getvalue())
        self.assertEqual(row["voice_end_ms"], 384)
        self.assertEqual(row["reason"], "pause")
        self.assertIsNone(row["delay_ms"])
