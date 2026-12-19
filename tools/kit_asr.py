"""Local WhisperKit benchmark bridge. Only for the designated test WAV."""

import json
import subprocess
import tempfile
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace


@contextmanager
def whisperkit(runner, model, tokenizer):
    with (
        tempfile.TemporaryDirectory() as directory,
        subprocess.Popen(
            [str(runner.resolve()), str(model.resolve()), str(tokenizer.resolve())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as process,
    ):
        try:
            yield _Bridge(process, Path(directory) / "window.wav")
        finally:
            process.stdin.close()
            process.wait()


class _Bridge:
    def __init__(self, process, path):
        self.process = process
        self.path = path
        self.rss = 0
        self.receive("ready")

    def receive(self, expected):
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError("WhisperKit stopped before sending a result")
        data = json.loads(line)
        if data["event"] != expected:
            raise ValueError(f"expected a WhisperKit {expected} event")
        self.rss = data["peak_rss_mb"]
        return data

    def transcribe(self, samples, *, language, word_timestamps, **options):
        if language != "ja" or options["vad_filter"]:
            raise ValueError("expected pre-segmented Japanese audio")
        with wave.open(str(self.path), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            w.writeframes((samples * 32768).astype("<i2").tobytes())
        print(
            f"{self.path}\t{int(word_timestamps)}", file=self.process.stdin, flush=True
        )
        result = self.receive("result")
        self.native_ms = result["elapsed_ms"]
        segments = []
        for s in result["segments"]:
            words = [SimpleNamespace(**word) for word in s["words"]]
            segments.append(
                SimpleNamespace(
                    start=s["start"], end=s["end"], text=s["text"], words=words
                )
            )
        return segments, SimpleNamespace(language=language)
