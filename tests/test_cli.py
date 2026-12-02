"""Use real Core arguments and cues, without a GPU, weights or recording permission."""

import io
import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from voxora_core import Cue
from voxora_live.cli import main


class LiveCLI(unittest.TestCase):
    def setUp(self):
        self.pcm = bytes(32 * 800) + b"\x00\x10" * 16000
        self.output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        self.model = Mock()
        self.model.transcribe_pcm.return_value = [
            Cue(800, 1800, "Open the door.", "请开门。")
        ]

    def test_pcm_to_json(self):
        input_stream = io.TextIOWrapper(io.BytesIO(self.pcm))
        with (
            patch("voxora_core.cli.build_pipeline", return_value=self.model) as build,
            patch("sys.stdin", input_stream),
            patch("sys.stdout", self.output),
        ):
            self.assertEqual(main(["--stdin", "--source", "en", "--target", "zh"]), 0)
        self.assertEqual(build.call_args.args[0].target, "zh")
        self.model.transcribe_pcm.assert_called_once_with(self.pcm[32 * 640 :], 640)
        self.assertEqual(
            json.loads(self.output.buffer.getvalue()),
            {"start_ms": 800, "end_ms": 1800, "target_text": "请开门。"},
        )

    def test_capture_routes_only_selected_bundle(self):
        capture = SimpleNamespace(stdout=io.BytesIO(self.pcm), wait=lambda: 0)
        panel = SimpleNamespace(stdin=io.BytesIO())
        with (
            patch("voxora_core.cli.build_pipeline", return_value=self.model),
            patch(
                "voxora_live.cli.helper",
                side_effect=[nullcontext(panel), nullcontext(capture)],
            ) as helper,
            patch("sys.platform", "darwin"),
            patch("sys.stdout", self.output),
        ):
            self.assertEqual(
                main(["--app", "test.example", "--overlay", "--bilingual"]), 0
            )
        self.assertEqual(
            [call.args for call in helper.call_args_list],
            [("overlay",), ("capture", "test.example")],
        )
        self.assertIn("请开门。", panel.stdin.getvalue().decode())

    def test_rejects_ambiguous_capture_before_loading_models(self):
        with (
            patch("voxora_core.cli.build_pipeline") as build,
            patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit) as result,
        ):
            main(["--app", "test.example", "--system"])
        self.assertEqual(result.exception.code, 2)
        build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
