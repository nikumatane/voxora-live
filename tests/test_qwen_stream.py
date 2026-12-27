import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from tools.benchmark_qwen_stream import compare
from voxora_live.speech import Phrase


class QwenStreamTests(unittest.TestCase):
    def setUp(self):
        self.model = Mock()
        self.model.transcribe.return_value.text = "ordinary"
        self.model.init_streaming.side_effect = lambda **kwargs: []
        self.model.feed_audio.side_effect = lambda audio, state: [*state, audio]
        self.model.finish_streaming.return_value = SimpleNamespace(text="streaming")
        pcm = b"\x00\x01" * (16 * 640) + b"\x00\x10" * (16 * 32)
        self.window = Phrase(0, pcm, 672, 672, "eof")

    def test_same_full_window_gain_tail_and_warmup_exclusion(self):
        clock = iter([0, 0.04, 0.15])
        (row,) = compare(self.model, [self.window], "ja", 640, clock=clock.__next__)
        self.assertEqual(self.model.transcribe.call_count, 2)
        self.assertEqual(self.model.finish_streaming.call_count, 2)
        self.model.init_streaming.assert_called_with(
            language="Japanese", chunk_size_sec=0.64, max_new_tokens=80
        )
        chunks = self.model.finish_streaming.call_args.args[0]
        self.assertEqual(list(map(len, chunks)), [10240, 512])
        full = self.model.transcribe.call_args.args[0]
        np.testing.assert_array_equal(np.concatenate(chunks), full)
        self.assertEqual(full[0], 512 / 32768)
        self.assertAlmostEqual(row["direct_compute_ms"], 40)
        self.assertAlmostEqual(row["stream_compute_ms"], 110)
        self.assertNotIn("direct_text", row)
        self.assertNotIn("stream_text", row)

    def test_each_window_starts_fresh_and_text_is_opt_in(self):
        windows = [self.window, self.window._replace(offset_ms=672, ready_ms=1344)]
        rows = list(compare(self.model, windows, "en", 336, include_source=True))
        self.assertEqual(self.model.init_streaming.call_count, 3)
        self.assertEqual(self.model.feed_audio.call_count, 6)
        self.assertEqual(len(self.model.finish_streaming.call_args.args[0]), 2)
        self.assertEqual(rows[1]["index"], 2)
        self.assertEqual(rows[1]["offset_ms"], 672)
        self.assertEqual(rows[1]["direct_text"], "ordinary")
        self.assertEqual(rows[1]["stream_text"], "streaming")
