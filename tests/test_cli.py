"""Use real Core arguments and cues, without a GPU, weights or recording permission."""

import io
import json
import os
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

from voxora_core import LANGUAGES, Cue

from voxora_live.cli import main, render


class LiveCLI(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "本地 models"
        self.enterContext(
            patch.dict(os.environ, VOXORA_MODELS=str(self.root), clear=True)
        )
        self.pcm = bytes(32 * 800) + b"\x00\x20" * 16000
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
            self.assertEqual(
                main(
                    [
                        "--stdin",
                        "--source",
                        "en",
                        "--target",
                        "zh",
                        "--vad",
                        "rms",
                        "--no-metrics",
                    ]
                ),
                0,
            )
        self.assertEqual(build.call_args.args[0].target, "zh")
        self.assertEqual(build.call_args.args[0].asr, self.root / "whisper-small")
        self.assertEqual(
            build.call_args.args[0].mt, self.root / "Hy-MT3-1.8B-Q4_K_M.gguf"
        )
        self.model.transcribe_pcm.assert_called_once_with(self.pcm[32 * 400 :], 400)
        self.assertEqual(
            json.loads(self.output.buffer.getvalue()),
            {"start_ms": 800, "end_ms": 1800, "target_text": "请开门。"},
        )

    def test_model_list_uses_shared_directory_without_inference(self):
        out = io.StringIO()
        with (
            patch("sys.argv", ["voxora-live", "models", "list"]),
            patch("sys.stdout", out),
            patch("voxora_core.cli.build_pipeline") as build,
        ):
            self.assertEqual(main(), 0)
        state = json.loads(out.getvalue())
        self.assertEqual(state["directory"], str(self.root))
        self.assertEqual(state["selected"], "small")
        self.assertFalse(self.root.exists())
        build.assert_not_called()

    def test_language_catalog_comes_from_core_without_inference(self):
        out = io.StringIO()
        with (
            patch.dict(LANGUAGES, fr="法语"),
            patch("sys.stdout", out),
            patch("voxora_core.cli.build_pipeline") as build,
        ):
            self.assertEqual(main(["languages", "--json"]), 0)
            self.assertEqual(
                json.loads(out.getvalue()),
                [{"code": code, "name": name} for code, name in LANGUAGES.items()],
            )
        self.assertFalse(self.root.exists())
        build.assert_not_called()

    def test_same_language_shows_only_one_line_and_keeps_both_json_fields(self):
        text = "Open the door."
        self.model.transcribe_pcm.return_value = [Cue(0, 1000, text, text)]
        out, overlay = io.StringIO(), io.BytesIO()
        with patch("sys.stdout", out):
            render(self.model, [(0, self.pcm)], bilingual=True, overlay=overlay)
        data = json.loads(out.getvalue())
        self.assertEqual((data["source_text"], data["target_text"]), (text, text))
        self.assertEqual(overlay.getvalue().decode(), text + "\n")

    def test_overlay_groups_languages_and_preserves_one_record_per_batch(self):
        self.model.transcribe_pcm.side_effect = [
            [
                Cue(0, 300, "Good\nmorning.", "早上好。"),
                Cue(300, 400, "2026", "2026"),
                Cue(400, 800, "Hi!", "你\r\n好！"),
            ],
            [Cue(800, 1000, "Yes", "是的")],
        ]
        out, overlay = io.StringIO(), io.BytesIO()
        with patch("sys.stdout", out):
            render(
                self.model,
                [(0, self.pcm), (800, self.pcm)],
                bilingual=True,
                overlay=overlay,
            )
        self.assertEqual(
            overlay.getvalue().decode(),
            "Good morning.  Hi!\u2028早上好。  2026  你 好！\nYes\u2028是的\n",
        )
        records = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(records), 4)
        self.assertEqual(records[0]["source_text"], "Good\nmorning.")
        self.assertEqual(records[2]["target_text"], "你\r\n好！")

    def test_list_overlay_retains_each_whisper_cue_in_one_batch(self):
        self.model.transcribe_pcm.return_value = [
            Cue(0, 300, "Good\nmorning.", "早上好。"),
            Cue(300, 800, "Hi!", "你好！"),
        ]
        overlay = io.BytesIO()
        with (
            patch.dict(
                os.environ,
                VOXORA_OVERLAY_V2="1",
                VOXORA_CAPTION_APPEARANCE='{"layout":"bubbles"}',
            ),
            patch("sys.stdout", io.StringIO()),
        ):
            render(self.model, [(0, self.pcm)], bilingual=True, overlay=overlay)
        entries = [json.loads(line) for line in overlay.getvalue().splitlines()]
        self.assertEqual([line["id"] for line in entries], [1, 2])
        self.assertEqual(entries[0]["source"], "Good morning.")
        self.assertEqual(entries[1]["target"], "你好！")

    def test_install_and_select_forward_arguments_and_status(self):
        with patch("voxora_core.models.main", return_value=130) as command:
            for action in ("install", "select"):
                args = [action, "--profile", "base", "--client", "live"]
                self.assertEqual(main(["models", *args]), 130)
                command.assert_called_with(args)

    def test_explicit_paths_override_environment_then_live_selection(self):
        with (
            patch("voxora_live.speech.SileroVAD"),
            patch.dict(os.environ, VOXORA_ASR="env-asr"),
            patch("voxora_core.cli.build_pipeline", return_value=self.model) as build,
            patch(
                "voxora_core.models.selected_paths",
                return_value=(Path("base"), Path("shared.gguf")),
            ) as selected,
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO())),
            patch("sys.stdout", self.output),
        ):
            self.assertEqual(main(["--stdin"]), 0)
            args = build.call_args.args[0]
            self.assertEqual(
                (args.asr, args.mt), (Path("env-asr"), Path("shared.gguf"))
            )
            os.environ["VOXORA_MT"] = "env.gguf"
            self.assertEqual(main(["--stdin", "--asr", "custom"]), 0)
            args = build.call_args.args[0]
            self.assertEqual((args.asr, args.mt), (Path("custom"), Path("env.gguf")))
            selected.assert_called_once_with("live")

    def test_timing_does_not_change_subtitles_or_log_their_text(self):
        results = []
        for opts in ([], ["--no-metrics"]):
            output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
            log = io.StringIO()
            with (
                patch("voxora_live.speech.SileroVAD", return_value=lambda _: 0.9),
                patch("voxora_core.cli.build_pipeline", return_value=self.model),
                patch("sys.stdin", io.TextIOWrapper(io.BytesIO(self.pcm))),
                patch("sys.stdout", output),
                patch("sys.stderr", log),
            ):
                self.assertEqual(main(["--stdin", "--bilingual", *opts]), 0)
            results.append(output.buffer.getvalue())
            if opts:
                self.assertEqual(log.getvalue(), "")
                self.assertNotIn("timing", self.model.transcribe_pcm.call_args.kwargs)
            else:
                self.assertNotIn("Open the door", log.getvalue())
                values = [
                    json.loads(line.removeprefix("voxora-metrics: "))
                    for line in log.getvalue().splitlines()
                ]
                self.assertEqual(
                    [v["event"] for v in values], ["startup", "splitter", "batch"]
                )
                row = values[-1]
                self.assertEqual((row["cues"], row["index"], row["dropped"]), (1, 1, 0))
                self.assertLessEqual(row["first_ms"], row["total_ms"])
                self.assertIsNone(row["overlay_index"])
                self.assertNotIn("target_text", row)
                self.assertNotIn("source_text", row)
        self.assertEqual(results[0], results[1])

    def test_capture_routes_only_selected_bundle(self):
        log = io.StringIO()
        capture = SimpleNamespace(stdout=io.BytesIO(self.pcm), wait=lambda: 0)
        panel = SimpleNamespace(stdin=io.BytesIO())
        with (
            patch("voxora_live.speech.SileroVAD", return_value=lambda _: 0.9),
            patch("voxora_core.cli.build_pipeline", return_value=self.model),
            patch(
                "voxora_live.cli.helper",
                side_effect=[nullcontext(panel), nullcontext(capture)],
            ) as helper,
            patch("sys.platform", "darwin"),
            patch("sys.stderr", log),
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
        self.assertTrue(all(call.kwargs["timed"] for call in helper.call_args_list))
        row = json.loads(
            log.getvalue().splitlines()[-1].removeprefix("voxora-metrics: ")
        )
        self.assertEqual(row["overlay_index"], 1)
        self.assertGreaterEqual(row["overlay_write_ns"], row["voice_ns"])
        self.assertEqual(
            self.model.transcribe_pcm.call_args.kwargs,
            {"live": True, "overlap_ms": 0, "timing": ANY},
        )

    def test_only_standard_single_caption_capture_starts_long_previews(self):
        for layout, options, expected in (
            ("floating", [], True),
            ("classic", ["--no-metrics"], True),
            ("reading", [], False),
            ("bubbles", [], False),
            ("floating", ["--low-latency"], False),
            ("floating", ["--vad", "rms"], False),
        ):
            with (
                self.subTest(layout=layout, options=options),
                patch.dict(
                    os.environ,
                    VOXORA_OVERLAY_V2="1",
                    VOXORA_CAPTION_APPEARANCE=json.dumps({"layout": layout}),
                ),
                patch("sys.platform", "darwin"),
                patch("sys.stdout", self.output),
                patch("sys.stderr", io.StringIO()),
                patch("voxora_live.cli.build_session", return_value=self.model),
                patch("voxora_live.cli.split", return_value=iter(())) as split,
                patch(
                    "voxora_live.cli.helper",
                    side_effect=[
                        nullcontext(SimpleNamespace(stdin=io.BytesIO())),
                        nullcontext(
                            SimpleNamespace(stdout=io.BytesIO(), wait=lambda: 0)
                        ),
                    ],
                ),
            ):
                self.assertEqual(
                    main(["--app", "test.example", "--overlay", *options]), 0
                )
                self.assertEqual(split.call_args.kwargs["long_preview"], expected)

    def test_default_overlap_and_opt_out_on_continuous_speech(self):
        for extra, overlap in [([], 960), (["--overlap-ms", "0"], 0)]:
            raw = b"\x00\x20" * 16000 * 6
            self.model.reset_mock()
            with (
                self.subTest(overlap=overlap),
                patch("voxora_live.speech.SileroVAD", return_value=lambda _: 0.9),
                patch("voxora_core.cli.build_pipeline", return_value=self.model),
                patch("sys.stdin", io.TextIOWrapper(io.BytesIO(raw))),
                patch("sys.stdout", self.output),
            ):
                self.assertEqual(main(["--stdin", *extra]), 0)
            first, second = self.model.transcribe_pcm.call_args_list
            self.assertEqual(
                first.kwargs, {"live": True, "overlap_ms": 0, "timing": ANY}
            )
            self.assertEqual(
                second.args, (raw[(4992 - overlap) * 32 :], 4992 - overlap)
            )
            self.assertEqual(
                second.kwargs, {"live": True, "overlap_ms": overlap, "timing": ANY}
            )

    def test_low_latency_reaches_silero_only(self):
        with (
            patch("voxora_core.cli.build_pipeline", return_value=self.model) as build,
            patch("voxora_live.cli.split", return_value=iter(())) as split,
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO(self.pcm))),
            patch("sys.stdout", self.output),
            patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(main(["--stdin", "--low-latency"]), 0)
            self.assertTrue(split.call_args.kwargs["low_latency"])
            with self.assertRaises(SystemExit) as failed:
                main(["--stdin", "--vad", "rms", "--low-latency"])
            self.assertEqual(failed.exception.code, 2)
            build.assert_called_once()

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
