import io
import json
import unittest
from unittest.mock import patch

from tools.summarize_live import summarize


def run(stats, lines):
    yield io.StringIO(
        "model diagnostic\n{not JSON}\n"
        + "".join(
            json.dumps(
                {"index": i, "cues": int(t is not None), "first_ms": t, "final_ms": f}
            )
            + "\n"
            for i, (t, f) in enumerate(stats, 1)
        )
    )
    yield io.StringIO(
        "".join(
            json.dumps({"index": i, "state": s, "text": t}) + "\n" for i, s, t in lines
        )
    )


class SummaryTests(unittest.TestCase):
    def test_review_blocks_do_not_count_as_foreground(self):
        stats, lines = run([(120, 50)], [(1, "final", "done")])
        extra = '{"state":"revision","first_index":1,"last_index":1}\n'
        with patch(
            "tools.summarize_live.open",
            side_effect=[stats, io.StringIO(lines.read() + extra)],
        ):
            self.assertEqual(summarize(["a"])["windows"], 1)

    def test_pool_windows_with_local_indices_and_count_retractions(self):
        a = run(
            [(100, 70), (None, None)],
            [
                (1, "draft", "old"),
                (1, "draft", "ＧＰＵ  ７"),
                (1, "partial", "GPU"),
                (1, "final", "gpu-7.0"),
                (2, "draft", "今天"),
                (2, "clear", ""),
            ],
        )
        b = run(
            [(400, 50), (200, 60)],
            [
                (1, "draft", "昨日"),
                (1, "final", "明日"),
                (2, "final", "private"),
            ],
        )
        with patch("tools.summarize_live.open", side_effect=[*a, *b]):
            result = summarize(["a", "b"])
        self.assertEqual(
            result,
            {
                "windows": 4,
                "timed_windows": 3,
                "timed_pct": 75.0,
                "drafts": 3,
                "rewrites": 2,
                "coverage_pct": 75.0,
                "rewrite_pct": 66.7,
                "first_ms_p50": 200,
                "first_ms_p95": 400,
                "final_ms_p50": 60,
                "final_ms_p95": 70,
            },
        )

    def test_even_median_nearest_rank_and_no_drafts(self):
        logs = run(
            [(i * 10, i) for i in range(1, 21)],
            [(i, "final", "yes") for i in range(1, 21)],
        )
        with patch("tools.summarize_live.open", side_effect=logs):
            result = summarize(["a"])
        self.assertEqual(result["first_ms_p50"], 105)
        self.assertEqual(result["first_ms_p95"], 190)
        self.assertEqual(result["coverage_pct"], 0)
        self.assertIsNone(result["rewrite_pct"])

    def test_reject_missing_or_incomplete_logs(self):
        for logs in [
            run([(90, 30)], []),
            run([], [(1, "final", "x")]),
            run([(90, 30)], [(1, "draft", "x")]),
            run([(90, None)], [(1, "final", "x")]),
        ]:
            with (
                patch("tools.summarize_live.open", side_effect=logs),
                self.assertRaises(ValueError),
            ):
                summarize(["a"])
