import io
import unittest

from voxora_live.speech import Phrase, phrases


def pcm(ms, value=0):
    return value.to_bytes(2, "little", signed=True) * (16 * ms)


def detect(block):
    return 0.9 if any(block) else 0.0


def recording_detector(seen):
    def record(frame):
        seen.append(frame)
        return detect(frame)

    return record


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
        self.assertEqual(result, [Phrase(64, raw[64 * 32 :], 480, 480, "eof")])

    def test_pause_budget_shortens_as_speech_gets_longer(self):
        for voice, pause in [(320, 640), (2400, 256), (3840, 160)]:
            with self.subTest(voice=voice):
                raw = pcm(voice, 500) + pcm(pause)
                result = list(phrases(io.BytesIO(raw + pcm(320)), 45, detect))
                self.assertEqual(
                    result, [Phrase(0, raw, voice + pause, voice, "pause")]
                )

    def test_low_latency_waits_for_a_gap_and_protects_short_replies(self):
        for voice, pause in [(320, 448), (1984, 448), (2016, 96), (3840, 96)]:
            with self.subTest(voice=voice):
                raw = pcm(voice, 500) + pcm(pause)
                result = list(
                    phrases(io.BytesIO(raw + pcm(320)), 45, detect, low_latency=True)
                )
                self.assertEqual(
                    result, [Phrase(0, raw, voice + pause, voice, "pause")]
                )
        # A two-frame gap in ongoing speech must not split the phrase.
        raw = pcm(2400, 500) + pcm(64) + pcm(320, 500)
        self.assertEqual(
            list(phrases(io.BytesIO(raw), 45, detect, low_latency=True)),
            [Phrase(0, raw, 2784, 2784, "eof")],
        )

    def test_low_latency_preserves_forced_overlap_and_continuation_grace(self):
        raw = pcm(5312, 500) + pcm(320)
        first, second = phrases(io.BytesIO(raw), 45, detect, low_latency=True)
        self.assertEqual((first.ready_ms, first.reason), (4992, "len"))
        self.assertEqual(
            second, Phrase(4032, raw[4032 * 32 : 5568 * 32], 5568, 5312, "pause")
        )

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
            second, Phrase(5312, pcm(320) + pcm(160, -500), 5792, 5792, "eof")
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
        self.assertEqual(result, [Phrase(0, raw, 101, 101, "eof")])
        with self.assertRaisesRegex(ValueError, "16-bit"):
            list(phrases(ShortReads(raw + b"x"), 45, detect))
