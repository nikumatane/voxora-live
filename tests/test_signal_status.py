import io
import json
import unittest
from contextlib import redirect_stderr
from threading import Event
from unittest.mock import patch

from voxora_live.signal_status import WAIT_SECONDS, SignalStatus
from voxora_live.stream import latest, segments


class SignalStatusTests(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(
            patch("voxora_live.signal_status.monotonic", return_value=0)
        )
        self.log = io.StringIO()
        self.enterContext(redirect_stderr(self.log))

    def assert_states(self, *states):
        events = [
            json.loads(line.removeprefix("voxora-metrics: "))
            for line in self.log.getvalue().splitlines()
        ]
        self.assertEqual(
            events, [{"event": "signal", "state": state} for state in states]
        )

    def test_no_pcm_then_recovery_then_caption(self):
        status = SignalStatus(io.BytesIO(b"\x2d\x00" * 2), 45)
        self.clock.return_value = WAIT_SECONDS - 0.01
        self.assertTrue(status.tick())
        self.assert_states()
        for t in (WAIT_SECONDS, WAIT_SECONDS + 1):
            self.clock.return_value = t
            self.assertTrue(status.tick())
        self.assert_states("no_pcm")
        self.assertEqual(status.read(2), b"\x2d\x00")
        status.tick()
        self.assert_states("no_pcm", "listening")
        status.caption()
        self.clock.return_value += 60
        self.assertFalse(status.tick())
        self.assertEqual(status.read(2), b"\x2d\x00")
        self.assert_states("no_pcm", "listening")

    def test_sustained_input_levels(self):
        for sample, state in [(0, "silent"), (44, "quiet"), (-45, "audio")]:
            with self.subTest(sample=sample):
                self.log.seek(0)
                self.log.truncate()
                self.clock.return_value = 0
                frame = sample.to_bytes(2, "little", signed=True) * 512
                status = SignalStatus(io.BytesIO(frame * (WAIT_SECONDS + 2)), 45)
                for t in range(WAIT_SECONDS + 2):
                    self.clock.return_value = t
                    self.assertEqual(status.read(len(frame)), frame)
                    self.assertTrue(status.tick())
                    if t < WAIT_SECONDS:
                        self.assert_states()
                self.assert_states(state)

    def test_does_not_consume_or_hide_a_truncated_sample(self):
        status = SignalStatus(io.BytesIO(b"x"), 45)
        with self.assertRaisesRegex(ValueError, "16-bit"):
            list(segments(status, 45))
        self.assert_states()

    def test_idle_check_while_capture_is_blocked(self):
        resume = Event()

        def produce():
            self.assertTrue(resume.wait(timeout=4))
            yield (0, b"pcm")

        def report():
            resume.set()
            return False

        self.assertEqual(list(latest(produce(), on_idle=report)), [(0, b"pcm")])
