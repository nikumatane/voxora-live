"""Exercise causal input and queue timing without requiring MLX or a model."""

import unittest
from unittest.mock import Mock

from tools.benchmark_native import frames, measure


class NativeTests(unittest.TestCase):
    def test_feed_only_arrived_frames_and_flush_once(self):
        model = Mock()
        session = model.create_streaming_session.return_value
        session.input_sample_rate = 16000
        session.done = False
        responses = iter([[], ["こん"], ["にちは"]])

        def step(max_decode_tokens):
            self.assertEqual(max_decode_tokens, 16)
            session.done = session.close.called
            return next(responses)

        session.step.side_effect = step
        sync = Mock()
        stream = frames(model, b"\x00\x80" * 1600, 80, sync)
        self.assertEqual(next(stream), (80, "", False))
        session.feed.assert_called_once()
        self.assertEqual(len(session.feed.call_args.args[0]), 1280)
        self.assertEqual(session.feed.call_args.args[0][0], -1)
        self.assertEqual(next(stream), (100, "こん", False))
        self.assertEqual(len(session.feed.call_args.args[0]), 320)
        session.close.assert_not_called()
        self.assertEqual(list(stream), [(100, "こんにちは", True)])
        session.close.assert_called_once()
        self.assertEqual(sync.call_count, 3)
        model.create_streaming_session.assert_called_once()

    def test_count_untranslated_steps_and_flush(self):
        events = [(80, "今", False), (160, "今天", False), (160, "今天好", True)]
        clock = iter([0, 0.05, 0.05, 0.09, 0.09, 0.1, 0.1])
        row = measure(events, clock=clock.__next__)
        self.assertEqual(row["duration_ms"], 160)
        self.assertAlmostEqual(row["rtf"], 0.625)
        self.assertAlmostEqual(row["first_ms"], 200)
        self.assertAlmostEqual(row["flush_delay_ms"], 50)

    def test_require_complete_session(self):
        for events in ([], [(80, "abc", False)], [(0, "", True)]):
            with self.assertRaisesRegex(RuntimeError, "missing audio"):
                measure(events)
