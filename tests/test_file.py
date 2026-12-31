"""Check the GUI worker protocol with real input probing and SRT output."""

import io
import json
import os
import unittest
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from voxora_core import Cue

from voxora_live.cli import main


class FileCLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, VOXORA_MODELS=str(self.root), clear=True)
        )
        self.media = self.root / "对白 1.wav"
        with wave.open(str(self.media), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            wav.writeframes(bytes(32000))
        self.output = self.root / "字幕 1.srt"
        self.argv = ["file", str(self.media), "-o", str(self.output), "--source", "en"]
        self.build = self.enterContext(patch("voxora_core.cli.build_pipeline"))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.err = self.enterContext(redirect_stderr(io.StringIO()))

    def events(self):
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def test_local_glossary_is_forwarded_to_core(self):
        terms = self.root / "术语 1.json"
        terms.write_text('{"token":"词元"}', encoding="utf-8")
        self.build.return_value.transcribe.return_value = [Cue(0, 200, "token", "词元")]
        self.assertEqual(main(self.argv + ["--glossary", str(terms)]), 0)
        self.assertEqual(self.build.call_args.args[0].glossary, terms)

    def test_preview_progress_and_export(self):
        def transcribe(path, *, smart, progress):
            self.assertTrue(smart)
            self.assertEqual(path, self.media)
            yield Cue(100, 900, "Ready?", "准备好了吗？")
            progress(1000)

        self.build.return_value.transcribe.side_effect = transcribe
        self.assertEqual(
            main(self.argv + ["--target", "zh", "--smart", "--context", "--bilingual"]),
            0,
        )
        args = self.build.call_args.args[0]
        self.assertEqual(args.asr, self.root / "whisper-small")
        self.assertTrue(args.context)
        self.assertEqual(
            self.events(),
            [
                {"event": "start", "duration_ms": 1000},
                {
                    "event": "cue",
                    "start_ms": 100,
                    "end_ms": 900,
                    "source_text": "Ready?",
                    "target_text": "准备好了吗？",
                },
                {"event": "progress", "processed_ms": 1000},
                {"event": "done", "count": 1},
            ],
        )
        self.assertEqual(
            self.output.read_text(encoding="utf-8"),
            "1\n00:00:00,100 --> 00:00:00,900\nReady?\n准备好了吗？\n\n",
        )

    def test_same_language_and_explicit_models(self):
        self.build.return_value.transcribe.return_value = [Cue(0, 500, "Hi", "Hi")]
        with patch("voxora_live.cli._duration_ms", return_value=None):
            self.assertEqual(
                main(
                    self.argv
                    + [
                        "--target",
                        "en",
                        "--bilingual",
                        "--asr",
                        "custom",
                        "--mt",
                        "other",
                    ]
                ),
                0,
            )
        self.assertIsNone(self.events()[0]["duration_ms"])
        args = self.build.call_args.args[0]
        self.assertEqual((args.asr, args.mt), (Path("custom"), Path("other")))
        self.assertEqual(self.output.read_text().count("Hi"), 1)

    def test_existing_output_and_invalid_media_fail_before_loading(self):
        self.output.write_text("previous")
        with self.assertRaises(SystemExit):
            main(self.argv)
        self.assertEqual(self.output.read_text(), "previous")
        self.output.unlink()
        self.media.write_bytes(b"broken")
        with self.assertRaises(SystemExit):
            main(self.argv)
        self.media.unlink()
        with self.assertRaises(SystemExit):
            main(self.argv)
        self.build.assert_not_called()
        self.assertEqual(self.events(), [])

    def test_silence(self):
        self.build.return_value.transcribe.return_value = []
        with self.assertRaises(SystemExit) as error:
            main(self.argv)
        self.assertEqual(error.exception.code, 1)
        self.assertIn("未识别到语音", self.err.getvalue())
        self.assertFalse(self.output.exists())

    def test_failed_and_cancelled_jobs_leave_no_partial_srt(self):
        def partial(error):
            yield Cue(0, 500, "Hi", "你好")
            raise error

        self.build.return_value.transcribe.side_effect = [
            partial(RuntimeError("engine stopped")),
            partial(KeyboardInterrupt()),
        ]
        with self.assertRaises(SystemExit):
            main(self.argv)
        self.assertFalse(self.output.exists())
        self.assertEqual(main(self.argv), 130)
        self.assertFalse(self.output.exists())
        self.assertEqual([e["event"] for e in self.events()], ["start", "cue"] * 2)
