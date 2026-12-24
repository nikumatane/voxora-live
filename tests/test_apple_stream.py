"""Mandarin segmenter tests. No speech service, microphone or model."""

import unittest

from voxora_live.apple_stream import AppleSegmenter


def update(segmenter, text, end, *, start=0, final=False):
    return list(
        segmenter.feed(
            {
                "text": text,
                "is_final": final,
                "start_ms": start,
                "end_ms": end,
                "wall_ms": end + 20,
            }
        )
    )


class AppleStreamTests(unittest.TestCase):
    def test_punctuation_commits_before_apple_without_repeating_the_paragraph(self):
        s = AppleSegmenter("fast")
        (draft,) = update(s, "最近天气", 1000)
        self.assertEqual((draft["state"], draft["text"]), ("draft", "最近天气"))
        self.assertEqual(update(s, "最近天气不错", 2000), [])
        (first,) = update(s, "最近天气不错，", 3000)
        self.assertEqual((first["index"], first["state"]), (1, "final"))
        self.assertEqual(
            (first["end_ms"], first["audio_ms"], first["at_ms"]), (2000, 3000, 3020)
        )
        (second,) = update(s, "最近天气不错。走吧！", 4000)
        self.assertEqual((second["index"], second["text"]), (2, "走吧！"))
        self.assertEqual(update(s, "最近天气不错，走吧。", 4000, final=True), [])
        (third,) = update(s, "好", 5000, start=4100, final=True)
        self.assertEqual(
            (third["index"], third["text"], third["start_ms"]), (3, "好", 4100)
        )

    def test_quality_waits_for_a_distinct_audio_batch(self):
        s = AppleSegmenter("quality")
        self.assertEqual(update(s, "欢迎大家", 1000), [])
        self.assertEqual(update(s, "欢迎大家到", 1000), [])
        (draft,) = update(s, "欢迎大家来", 2000)
        self.assertEqual((draft["reason"], draft["text"]), ("agreement", "欢迎大家"))
        self.assertEqual(update(s, "欢迎大家来看看", 3000), [])
        (full,) = update(s, "欢迎大家来看看。", 3000)
        self.assertEqual(full["text"], "欢迎大家来看看。")
        self.assertEqual(full["index"], draft["index"])

    def test_cursor_survives_earlier_rewrite_and_temporary_shortening(self):
        s = AppleSegmenter("fast")
        (first,) = update(s, "我喜欢看电影。今", 1200)
        self.assertEqual(first["text"], "我喜欢看电影。")
        self.assertEqual(update(s, "我喜欢", 1500), [])
        (last,) = update(s, "我很喜欢看电影，今天去。", 2500, final=True)
        self.assertEqual(last["text"], "今天去。")

    def test_transient_duplicate_does_not_move_the_next_boundary(self):
        s = AppleSegmenter("fast")
        update(s, "一起去旅行。", 1000)
        self.assertEqual(update(s, "一起去旅旅行明", 2000), [])
        (last,) = update(s, "一起去旅行。明天见。", 3000)
        self.assertEqual(last["text"], "明天见。")

    def test_empty_apple_final_clears_a_pending_draft(self):
        s = AppleSegmenter("fast")
        (draft,) = update(s, "临时草稿", 1000)
        (clear,) = update(s, "", 1100, final=True)
        self.assertEqual((clear["state"], clear["index"]), ("clear", draft["index"]))
        self.assertEqual(update(s, "。", 1200, final=True), [])

    def test_short_clauses_and_embedded_amounts(self):
        s = AppleSegmenter("fast")
        (line,) = update(s, "啊，我花费了1,200.50元。", 1000)
        self.assertEqual(line["text"], "啊，我花费了1,200.50元。")
        self.assertEqual(line["reason"], "stop")

    def test_forced_cut_keeps_uncommitted_suffix(self):
        for profile, limit in (("fast", 20), ("quality", 30)):
            with self.subTest(profile=profile):
                s = AppleSegmenter(profile)
                long = "长" * limit
                (line,) = update(s, long + "尾", 1000)
                self.assertEqual((line["text"], line["reason"]), (long, "length"))
                (tail,) = update(s, long + "尾声", 2000, final=True)
                self.assertEqual((tail["text"], tail["reason"]), ("尾声", "apple"))

    def test_translation_replaces_drafts_and_does_not_commit_retractions(self):
        from unittest.mock import Mock

        from voxora_core import Cue

        from tools.segment_apple import translate

        segmenter = AppleSegmenter("fast")
        source = [
            *update(segmenter, "我的草稿", 1000),
            *update(segmenter, "", 1200, final=True),
            *update(segmenter, "今天早上", 2200, start=1200),
            *update(segmenter, "今天早上好。", 3400, start=1200, final=True),
        ]
        session = Mock()
        session.preview_live.side_effect = [
            [Cue(0, 1000, "", "early")],
            [Cue(1200, 2200, "", "Good")],
        ]

        def reply(recognition, on_update):
            on_update("Go")
            on_update("Good morning")
            yield Cue(1200, 3400, "", "Good morning!")

        session.commit_live.side_effect = reply
        updates = []
        clock = iter(range(4000, 20000, 100)).__next__

        def publish(index, state, text):
            updates.append((index, state, text))
            return clock()

        (row,) = translate(session, source, publish, clock=clock)
        self.assertEqual(
            updates,
            [
                (1, "draft", "early"),
                (1, "clear", ""),
                (2, "draft", "Good"),
                (2, "partial", "Good morning"),
                (2, "final", "Good morning!"),
            ],
        )
        self.assertEqual(row["index"], 2)
        self.assertNotIn("source_text", row)
        self.assertLess(
            row["first_ms"] + row["onset_ms"], row["final_ms"] + row["end_ms"]
        )
        session.commit_live.assert_called_once()

    def test_same_audio_can_publish_two_complete_sentences(self):
        from voxora_core import Pipeline

        from tools.segment_apple import translate

        for profile in ["fast", "quality"]:
            for separate in [True, False]:
                with self.subTest(profile=profile, separate=separate):
                    segmenter = AppleSegmenter(profile)
                    events = (
                        update(segmenter, "今天很冷。", 1250, start=50)
                        if separate
                        else []
                    )
                    events.extend(
                        update(
                            segmenter,
                            "今天很冷。明天再去。",
                            1250,
                            start=50,
                            final=True,
                        )
                    )
                    session = Pipeline.from_engines(
                        None, None, source="zh", target="zh"
                    )
                    rows = list(
                        translate(
                            session, events, lambda *args: 1300, clock=lambda: 1300
                        )
                    )
                    self.assertEqual(len(rows), 2)
                    self.assertTrue(all(x["onset_ms"] < x["end_ms"] for x in rows))
