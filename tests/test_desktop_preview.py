"""Exercise the existing Mac child protocol with in-memory PCM and fake engines."""

import io
import json
import os
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from voxora_live.cli import main
from voxora_live.speech import Phrase
from voxora_live.stream import latest


class DesktopPreviewTests(unittest.TestCase):
    def setUp(self):
        self.site = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                VOXORA_TRIAL_QWEN="/local/model",
                VOXORA_TRIAL_SITE=self.site,
                clear=True,
            )
        )
        self.enterContext(patch.object(sys, "path", list(sys.path)))
        self.enterContext(patch("sys.platform", "darwin"))
        self.stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        self.log = io.StringIO()
        self.enterContext(patch("sys.stdout", self.stdout))
        self.enterContext(patch("sys.stderr", self.log))
        self.panel = io.BytesIO()
        pcm = np.full(25600, 4096, dtype="<i2").tobytes()
        capture = SimpleNamespace(stdout=io.BytesIO(pcm), wait=lambda: 0)
        self.enterContext(
            patch(
                "voxora_live.cli.helper",
                side_effect=lambda role, *a, **kw: nullcontext(
                    SimpleNamespace(stdin=self.panel) if role == "overlay" else capture
                ),
            )
        )
        self.enterContext(
            patch("voxora_live.desktop_preview.SileroVAD", return_value=lambda _: 0.9)
        )
        self.qwen = self.enterContext(patch("voxora_live.qwen.QwenASR"))
        self.mt = Mock()
        self.enterContext(
            patch.dict(sys.modules, llama_cpp=SimpleNamespace(Llama=self.mt))
        )
        self.selected = self.enterContext(
            patch(
                "voxora_core.models.selected_paths",
                return_value=(Path("whisper-small"), Path("selected.gguf")),
            )
        )
        self.qwen.return_value.transcribe.return_value = (
            [SimpleNamespace(start=0, end=1.6, text="Good\nmorning.", words=None)],
            SimpleNamespace(language="en"),
        )

    def test_qwen_uses_selected_glossary_without_context(self):
        terms = Path(self.site) / "本地 术语.json"
        terms.write_text('{"morning":"清晨"}', encoding="utf-8")
        chat = self.mt.return_value.create_chat_completion
        chat.return_value = iter(
            [{"choices": [{"delta": {"content": "清晨好"}, "finish_reason": "stop"}]}]
        )
        self.assertEqual(
            main(
                [
                    "--app",
                    "example",
                    "--source",
                    "en",
                    "--low-latency",
                    "--glossary",
                    str(terms),
                ]
            ),
            0,
        )
        self.assertIn("morning → 清晨", chat.call_args.kwargs["messages"][0]["content"])
        self.assertNotIn("清晨", self.log.getvalue())

    def test_bad_glossary_stops_before_loading_qwen_or_opening_capture(self):
        with patch("voxora_live.cli.helper") as helper, self.assertRaises(SystemExit):
            main(
                [
                    "--app",
                    "example",
                    "--source",
                    "en",
                    "--low-latency",
                    "--glossary",
                    str(Path(self.site) / "missing.json"),
                ]
            )
        self.assertIn("voxora-live: 无法读取术语表", self.log.getvalue())
        helper.assert_not_called()
        self.qwen.assert_not_called()

    def test_dynamic_drafts_only_reach_overlay_and_final_uses_selected_model(self):
        def translate(**kwargs):
            if kwargs.get("stream"):
                return [
                    {
                        "choices": [
                            {"delta": {"content": "早上好！"}, "finish_reason": "stop"}
                        ]
                    }
                ]
            return {
                "choices": [{"message": {"content": "早上好"}, "finish_reason": "stop"}]
            }

        self.mt.return_value.create_chat_completion.side_effect = translate
        # Deliver every probe deterministically, as if inference took no time.
        with patch(
            "voxora_live.desktop_preview.latest", side_effect=lambda items, **kw: items
        ):
            self.assertEqual(
                main(
                    [
                        "--app",
                        "example",
                        "--source",
                        "en",
                        "--target",
                        "zh",
                        "--threshold",
                        "45",
                        "--low-latency",
                        "--overlay",
                        "--bilingual",
                    ]
                ),
                0,
            )
        self.qwen.assert_called_once_with(Path("/local/model"))
        self.assertEqual(sys.path[-1], self.site)
        self.selected.assert_called_once_with("live")
        self.assertEqual(self.mt.call_args.kwargs["model_path"], "selected.gguf")
        self.assertEqual(
            json.loads(self.stdout.buffer.getvalue()),
            {
                "start_ms": 0,
                "end_ms": 1600,
                "source_text": "Good\nmorning.",
                "target_text": "早上好！",
            },
        )
        lines = self.panel.getvalue().decode().strip().split("\n")
        self.assertEqual(lines[0], "≈ 早上好")
        self.assertEqual(lines[-1], "Good morning.\u2028早上好！")
        self.assertNotIn("早上好", self.log.getvalue())
        events = [
            json.loads(line.removeprefix("voxora-metrics: "))
            for line in self.log.getvalue().splitlines()
        ]
        self.assertEqual([e["event"] for e in events], ["startup", "splitter", "batch"])
        row = events[-1]
        self.assertEqual(
            (row["overlay_index"], row["cues"], row["dropped"]), (len(lines), 1, 0)
        )
        self.assertLessEqual(row["first_ms"], row["total_ms"])
        self.assertGreaterEqual(row["queue_ms"], 0)

    def test_transcript_only_skips_translation_and_invisible_probes(self):
        self.assertEqual(
            main(
                [
                    "--app",
                    "example",
                    "--source",
                    "en",
                    "--target",
                    "en",
                    "--low-latency",
                    "--no-metrics",
                ]
            ),
            0,
        )
        self.mt.assert_not_called()
        self.qwen.return_value.transcribe.assert_called_once()
        self.assertEqual(self.log.getvalue(), "")
        self.assertEqual(
            json.loads(self.stdout.buffer.getvalue()),
            {"start_ms": 0, "end_ms": 1600, "target_text": "Good\nmorning."},
        )

    def test_trial_is_scoped_to_explicit_source_app_and_low_latency(self):
        with (
            patch("voxora_live.cli.build_session") as normal,
            patch("voxora_live.cli.split", return_value=iter(())),
        ):
            for args in (
                ["--app", "example", "--source", "zh"],
                ["--app", "example", "--low-latency"],
                ["--app", "example", "--source", "de", "--low-latency"],
                [
                    "--app",
                    "example",
                    "--source",
                    "ko",
                    "--low-latency",
                    "--asr",
                    "explicit",
                ],
                ["--system", "--source", "ja", "--low-latency"],
                ["--stdin", "--source", "en", "--low-latency"],
            ):
                with self.subTest(args=args):
                    self.assertEqual(main(args), 0)
            del os.environ["VOXORA_TRIAL_QWEN"]
            self.assertEqual(
                main(["--app", "example", "--source", "ja", "--low-latency"]), 0
            )
        self.assertEqual(normal.call_count, 7)
        self.assertNotIn(self.site, sys.path)
        self.qwen.assert_not_called()

    def test_load_failure_before_capture(self):
        with patch("voxora_live.cli.helper") as helper, self.assertRaises(SystemExit):
            self.qwen.side_effect = ImportError("missing mlx")
            main(["--app", "example", "--source", "zh", "--low-latency"])
        helper.assert_not_called()
        self.assertIn("missing mlx", self.log.getvalue())

    def test_a_slow_consumer_always_gets_finals_before_probes(self):
        release, queued = Event(), Event()

        def produce():
            yield Phrase(0, b"", 100, 100, "pause")
            release.wait(2)
            for i, reason in enumerate(
                ["probe", "draft", "pause", "preview", "len", "probe"], 1
            ):
                yield Phrase(i * 100, b"", i * 100 + 100, i * 100 + 100, reason)
            queued.set()

        dropped = Mock()
        source = latest(
            produce(),
            on_drop=dropped,
            speculative=lambda p: p.reason in ("probe", "preview", "draft"),
        )
        self.assertEqual(next(source).offset_ms, 0)
        release.set()
        self.assertTrue(queued.wait(2))
        self.assertEqual([p.offset_ms for p in source], [300, 500])
        dropped.assert_not_called()
