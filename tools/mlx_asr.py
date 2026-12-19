"""Optional MLX Whisper 0.4.3 adapter for the local speech benchmark."""

from pathlib import Path
from types import SimpleNamespace


class MLXWhisper:
    """Load one local FP16 model per process and decode pre-segmented audio."""

    def __init__(self, model_dir: Path):
        directory = model_dir.resolve(strict=True)
        if not (directory / "config.json").is_file() or not any(
            (directory / name).is_file()
            for name in ("weights.npz", "weights.safetensors")
        ):
            raise FileNotFoundError(
                f"expected a local MLX Whisper model in {directory}"
            )

        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        # Warm the same model cache used by transcribe, outside the first ASR call.
        self.model_path = str(directory)
        self.mx = mx
        ModelHolder.get_model(self.model_path, mx.float16)
        mx.synchronize()

    def transcribe(
        self,
        samples,
        *,
        language=None,
        word_timestamps=False,
        beam_size=None,
        condition_on_previous_text=False,
        vad_filter=False,
        vad_parameters=None,
        temperature=0.0,
    ):
        """Return eager Core-compatible segments. MLX always runs greedy search."""
        if vad_filter or condition_on_previous_text or temperature != 0.0:
            raise ValueError(
                "MLX benchmark requires external VAD, no ASR history and temperature 0"
            )
        from mlx_whisper import transcribe

        # Core also passes faster-whisper's beam_size and inactive vad_parameters.
        # mlx-whisper 0.4.3 does not implement beam search.
        result = transcribe(
            samples,
            path_or_hf_repo=self.model_path,
            language=language,
            word_timestamps=word_timestamps,
            temperature=0.0,
            fp16=True,
            condition_on_previous_text=False,
            verbose=None,
        )
        self.mx.synchronize()
        segments = []
        for row in result["segments"]:
            words = [SimpleNamespace(**word) for word in row.get("words", [])]
            segments.append(
                SimpleNamespace(
                    start=row["start"],
                    end=row["end"],
                    text=row["text"],
                    words=words or None,
                    avg_logprob=row.get("avg_logprob"),
                    no_speech_prob=row.get("no_speech_prob"),
                )
            )
        return segments, SimpleNamespace(language=result["language"])
