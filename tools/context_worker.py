"""Optional Qwen3-ASR process with independent translation state."""

import json
import multiprocessing
import sys
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from time import monotonic

from voxora_live.review import ReviewBlock


def read_terms(path):
    """Provide Qwen with a short list of source terms, never a transcript."""
    if path is None:
        return ""
    terms = " ".join(path.read_text(encoding="utf-8").split())
    if not terms or len(terms) > 512:
        raise ValueError("expected 1 to 512 characters of ASR terms")
    return terms


def _load(directory, gguf, source, target, terms):
    from llama_cpp import Llama
    from mlx_qwen3_asr import Session

    global recognizer, translator, language, destination, previous, vocabulary
    recognizer = Session(str(directory.resolve()))
    translator = Llama(model_path=str(gguf), n_ctx=2048, n_gpu_layers=-1, verbose=False)
    language = source
    destination = target
    vocabulary = terms
    previous = ""


def _correct(block, epoch, private):
    import numpy as np
    from benchmark_live import rss_mib
    from voxora_core import translate_text

    global previous
    names = {"zh": "Chinese", "ja": "Japanese", "ko": "Korean", "en": "English"}
    start = monotonic()
    samples = np.frombuffer(block.pcm, dtype="<i2").astype(np.float32) / 32768
    text = recognizer.transcribe(
        samples, language=names[language], context=vocabulary
    ).text.strip()
    decoded = monotonic()
    output = ""
    if text:
        output = translate_text(
            translator, text, source=language, target=destination, previous=previous
        )
        previous = text
    end = monotonic()
    row = {
        "state": "revision" if output else "unchanged",
        "first_index": block.first,
        "last_index": block.last,
        "start_ms": block.start_ms,
        "end_ms": block.end_ms,
        "asr_ms": (decoded - start) * 1000,
        "mt_ms": (end - decoded) * 1000,
        "at_ms": (end - epoch) * 1000,
        "peak_rss_mib": rss_mib(),
    }
    if not private and output:
        print(
            json.dumps(
                {**row, "text": output, "source_text": text}, ensure_ascii=False
            ),
            flush=True,
        )
    print(json.dumps(row), file=sys.stderr, flush=True)


def start_worker(stack, args):
    pool = stack.enter_context(
        ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        )
    )
    # Run model loading as a task to propagate errors before starting capture.
    pool.submit(
        _load,
        args.review,
        args.mt,
        args.source,
        args.target,
        read_terms(args.review_terms),
    ).result()
    return pool


def dispatch(events, pool, epoch, private):
    """The producer queues review blocks only after all their foreground finals."""
    pending = deque()
    for item in events:
        if not isinstance(item, ReviewBlock):
            yield item
            continue
        while pending and pending[0].done():
            pending.popleft().result()
        if len(pending) >= 2:
            raise RuntimeError("background review overrun, discard this trial")
        pending.append(pool.submit(_correct, item, epoch, private))
    for future in pending:
        future.result()
