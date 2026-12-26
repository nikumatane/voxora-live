"""Local Qwen3-ASR for non-overlapping Silero windows on Apple Silicon."""

from pathlib import Path
from types import SimpleNamespace

_NAMES = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean"}


class QwenASR:
    def __init__(self, model: Path):
        path = Path(model).resolve(strict=True)
        if not (path / "config.json").is_file() or not any(path.glob("*.safetensors")):
            raise FileNotFoundError(f"expected local Qwen3-ASR weights in {path}")
        from mlx_qwen3_asr import Session

        self.engine = Session(str(path))

    def transcribe(self, samples, *, language, vad_filter, word_timestamps, **options):
        if language not in _NAMES or vad_filter or word_timestamps:
            raise ValueError(
                "Qwen live requires a known language and non-overlapping speech windows"
            )

        # Core times iterator consumption as decoding, separately from setup.
        def segments():
            text = self.engine.transcribe(
                samples, language=_NAMES[language]
            ).text.strip()
            if text:
                yield SimpleNamespace(
                    text=text, start=0, end=len(samples) / 16000, words=None
                )

        return segments(), SimpleNamespace(language=language)
