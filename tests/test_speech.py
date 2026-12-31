import io
import unittest
from unittest.mock import Mock, patch

from voxora_live.speech import Phrase, phrases, split, transcribe


def pcm(ms, value=0):
    return value.to_bytes(2, "little", signed=True) * (16 * ms)


def detect(block):
    return 0.9 if any(block) else 0.0


def recording_detector(seen):
    def record(frame):
        seen.append(frame)
        return detect(frame)

    return record


def conversation(raw, **options):
    return list(
        phrases(
            io.BytesIO(raw),
            45,
            detect,
            low_latency=True,
            adaptive=True,
            conversational=True,
            overlap_ms=0,
            **options,
        )
    )


class ShortReads(io.BytesIO):
    def read(self, size):
        return super().read(min(size, 37))


class SpeechTests(unittest.TestCase):
    def test_neither_loud_music_nor_quiet_false_positives_start_a_phrase(self):
        music = pcm(6400, 9000)
        self.assertEqual(list(phrases(io.BytesIO(music), 45, lambda _: 0.1)), [])
        quiet = pcm(6400, 44)
        self.assertEqual(list(phrases(io.BytesIO(quiet), 45, lambda _: 0.9)), [])
        self.assertEqual(
            list(phrases(io.BytesIO(pcm(64, 500) + pcm(960)), 45, detect)), []
        )

    def test_hysteresis_and_pre_roll_preserve_a_soft_onset(self):
        raw = pcm(384, 100) + pcm(96, 500)
        scores = iter([0.4] * 12 + [0.5, 0.4, 0.35])
        result = list(phrases(io.BytesIO(raw), 45, lambda _: next(scores)))
        self.assertEqual(
            result, [Phrase(64, raw[64 * 32 :], 480, 480, "eof", voice_start_ms=384)]
        )

    def test_pause_budget_shortens_as_speech_gets_longer(self):
        for voice, pause in [(320, 640), (2400, 256), (3840, 160)]:
            with self.subTest(voice=voice):
                raw = pcm(voice, 500) + pcm(pause)
                result = list(phrases(io.BytesIO(raw + pcm(320)), 45, detect))
                self.assertEqual(
                    result,
                    [Phrase(0, raw, voice + pause, voice, "pause", voice_start_ms=0)],
                )

    def test_low_latency_waits_for_a_gap_and_protects_short_replies(self):
        for voice, pause in [(320, 448), (1984, 448), (2016, 96), (3840, 96)]:
            with self.subTest(voice=voice):
                raw = pcm(voice, 500) + pcm(pause)
                result = list(
                    phrases(io.BytesIO(raw + pcm(320)), 45, detect, low_latency=True)
                )
                self.assertEqual(
                    result,
                    [Phrase(0, raw, voice + pause, voice, "pause", voice_start_ms=0)],
                )
        # A two-frame gap in ongoing speech must not split the phrase.
        raw = pcm(2400, 500) + pcm(64) + pcm(320, 500)
        self.assertEqual(
            list(phrases(io.BytesIO(raw), 45, detect, low_latency=True)),
            [Phrase(0, raw, 2784, 2784, "eof", voice_start_ms=0)],
        )

    def test_low_latency_preserves_forced_overlap_and_continuation_grace(self):
        raw = pcm(5312, 500) + pcm(320)
        first, second = phrases(io.BytesIO(raw), 45, detect, low_latency=True)
        self.assertEqual((first.ready_ms, first.reason), (4992, "len"))
        self.assertEqual(
            second,
            Phrase(
                4032,
                raw[4032 * 32 : 5568 * 32],
                5568,
                5312,
                "pause",
                voice_start_ms=4992,
            ),
        )

    def test_conversation_keeps_brief_pauses_but_separates_replies(self):
        for voice, gap, windows in [
            (320, 352, 2),
            (960, 160, 1),
            (1600, 320, 1),
            (2400, 160, 1),
            (2400, 384, 2),
            (3776, 128, 2),
        ]:
            with self.subTest(voice=voice, gap=gap):
                raw = pcm(voice, 500) + pcm(gap) + pcm(960, 500) + pcm(512)
                result = conversation(raw)
                self.assertEqual(len(result), windows)
                self.assertEqual(result[-1].voice_end_ms, voice + gap + 960)
                if windows == 1:
                    self.assertEqual(result[0].pcm, raw[: result[0].ready_ms * 32])
                else:
                    self.assertEqual(result[0].voice_end_ms, voice)
        self.assertEqual(conversation(pcm(320, 500) + pcm(512))[0].ready_ms, 672)
        with self.assertRaisesRegex(ValueError, "adaptive"):
            list(phrases(io.BytesIO(b""), 45, detect, conversational=True))

    def test_conversation_previews_cover_the_pause_and_follow_resumed_speech(self):
        raw = pcm(2400, 500) + pcm(160) + pcm(320, 500) + pcm(512)
        first, second, final = conversation(raw, preview="guard")
        self.assertEqual([first.reason, second.reason], ["preview", "preview"])
        self.assertEqual([first.voice_end_ms, second.voice_end_ms], [2400, 2880])
        self.assertEqual(second.voice_end_ms, final.voice_end_ms)
        self.assertEqual(final.ready_ms - second.ready_ms, 160)
        self.assertEqual(conversation(raw), [final])

    def test_plain_conversation_transcribes_once_without_timing_or_previews(self):
        raw = pcm(512) + pcm(2400, 500) + pcm(160) + pcm(320, 500) + pcm(512)
        session = Mock()
        with patch("voxora_live.speech.SileroVAD", return_value=detect):
            events = split(
                io.BytesIO(raw),
                45,
                "silero",
                960,
                low_latency=True,
                conversational=True,
            )
            [(item, _, _)] = transcribe(session, events)
        self.assertIsNone(item.timing)
        self.assertEqual(
            (item.reason, item.offset_ms, item.voice_start_ms), ("pause", 192, 512)
        )
        self.assertEqual(item.voice_end_ms, 3392)
        session.transcribe_pcm.assert_called_once()

    def test_conversation_drafts_count_speech_only_and_keep_the_forced_limit(self):
        raw = pcm(320) + pcm(800, 500) + pcm(160) + pcm(4480, 500) + pcm(320)
        events = conversation(raw, dynamic=True)
        self.assertEqual(
            [(e.reason, e.ready_ms) for e in events],
            [
                ("probe", 320 + 768),
                ("draft", 320 + 1088 + 160),
                ("draft", 320 + 1792 + 160),
                ("len", 320 + 4992),
                ("pause", 320 + 800 + 160 + 4480 + 256),
            ],
        )
        for event in events:
            self.assertEqual(event.pcm, raw[event.offset_ms * 32 : event.ready_ms * 32])

    def test_forced_cuts_reuse_only_the_tail_without_feeding_it_to_vad_twice(self):
        raw = b"".join(pcm(32, 100 + i) for i in range(320))
        for overlap in (0, 960):
            with self.subTest(overlap=overlap):
                seen = []

                result = list(
                    phrases(
                        io.BytesIO(raw),
                        45,
                        recording_detector(seen),
                        overlap_ms=overlap,
                    )
                )
                self.assertEqual(b"".join(seen), raw)
                self.assertEqual([p.reason for p in result], ["len", "len", "eof"])
                self.assertEqual([p.ready_ms for p in result], [4992, 9984, 10240])
                self.assertEqual(
                    [p.offset_ms for p in result], [0, 4992 - overlap, 9984 - overlap]
                )
                for phrase in result:
                    start, end = phrase.offset_ms * 32, phrase.ready_ms * 32
                    self.assertEqual(phrase.pcm, raw[start:end])

    def test_silence_after_a_forced_cut_expires_the_old_tail(self):
        raw = pcm(4992, 500) + pcm(640) + pcm(160, -500)
        first, second = phrases(io.BytesIO(raw), 45, detect)
        self.assertEqual(first.reason, "len")
        self.assertEqual(
            second,
            Phrase(
                5312, pcm(320) + pcm(160, -500), 5792, 5792, "eof", voice_start_ms=5632
            ),
        )

    def test_residual_frames_do_not_retranslate_the_old_tail(self):
        for silence in (0, 256):
            raw = pcm(5056, 500) + pcm(silence)
            (first,) = phrases(io.BytesIO(raw), 45, detect)
            self.assertEqual(first.reason, "len")
            last = list(phrases(io.BytesIO(pcm(5088, 500) + pcm(silence)), 45, detect))[
                -1
            ]
            self.assertEqual(last.voice_end_ms, 5088)
            self.assertEqual(last.pcm, pcm(1056, 500) + pcm(silence))

    def test_short_reads_pad_only_the_detector_input_at_eof(self):
        raw = pcm(101, 500)
        seen = []

        result = list(phrases(ShortReads(raw), 45, recording_detector(seen)))
        self.assertEqual(seen, [pcm(32, 500)] * 3 + [pcm(5, 500) + pcm(27)])
        self.assertEqual(result, [Phrase(0, raw, 101, 101, "eof", voice_start_ms=0)])
        with self.assertRaisesRegex(ValueError, "16-bit"):
            list(phrases(ShortReads(raw + b"x"), 45, detect))
