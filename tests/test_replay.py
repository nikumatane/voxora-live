import io
import json
import unittest
import wave
from contextlib import redirect_stdout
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
            measure(SimpleNamespace(transcribe_pcm=lambda *_: []), reader, 180)
        self.assertIsNone(json.loads(capture.getvalue())["delay_ms"])
