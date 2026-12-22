"""Single-consumer, replace-in-place subtitles. Capture stays on a separate thread."""

from collections.abc import Callable, Iterable
from time import monotonic

from voxora_core import Pipeline

from .speech import Phrase
from .stream import speech_level


def progressive(
    session: Pipeline,
    events: Iterable[Phrase],
    publish: Callable[[int, str, str], None],
    *,
    clock: Callable[[], float] = monotonic,
    agreement: bool = False,
):
    """Publish cumulative window text and yield one timing record per final window.

    `draft` is speculative. `partial` streams an already accepted recognition.
    A window ends in `final` or `clear`. Only final text belongs in a transcript.
    """
    previous_end = 0
    index = 1
    proposal = None
    probe = None
    prefix = ""
    first = last_emit = None
    asr_ms = draft_mt_ms = 0.0
    for item in events:
        key = (item.offset_ms, item.voice_end_ms)
        reuse = (
            item.reason == "pause"
            and proposal is not None
            and key == proposal[0]
            and bool(proposal[1].fragments)
        )
        if reuse:
            recognition = proposal[1]
        else:
            begin = clock()
            recognition = session.recognize_live(
                speech_level(item.pcm),
                item.offset_ms,
                overlap_ms=max(0, previous_end - item.offset_ms),
            )
            asr_ms += (clock() - begin) * 1000
        if item.reason == "preview":
            proposal = key, recognition
            continue
        draft = item.reason in ("draft", "probe")
        if draft and agreement:
            from voxora_core.agreement import stable_prefix

            # Two independent translations of growing audio, not two successive
            # token updates of the same translation. Neither can enter history.
            if item.reason == "draft" and (probe is None or probe[0] != item.offset_ms):
                continue
            start = clock()
            text = " ".join(c.target_text for c in session.preview_live(recognition))
            draft_mt_ms += (clock() - start) * 1000
            if item.reason == "probe":
                probe = (item.offset_ms, text)
            else:
                prefix = stable_prefix(probe[1], text)
                if prefix:
                    publish(index, "draft", prefix)
                    first = last_emit = clock()
            continue
        completed = []

        def update(text, index=index, draft=draft, completed=completed, prefix=prefix):
            nonlocal first, last_emit
            now = clock()
            if last_emit is not None and now - last_emit < 0.080:
                return
            if not completed and sum(c.isalnum() for c in text) < 2:
                return
            current = " ".join([*completed, text])
            if prefix.startswith(current):
                return
            publish(index, "draft" if draft else "partial", current)
            last_emit = clock()
            if first is None:
                first = last_emit

        translate = session.preview_live if draft else session.commit_live
        start = clock()
        for cue in translate(recognition, on_update=update):
            completed.append(cue.target_text)
        mt_ms = (clock() - start) * 1000
        if draft:
            draft_mt_ms += mt_ms
            continue

        proposal = None
        probe = None
        prefix = ""
        previous_end = item.ready_ms
        if completed:
            publish(index, "final", " ".join(completed))
        elif first is not None:
            publish(index, "clear", "")
        done = clock()
        yield {
            "index": index,
            "reason": item.reason,
            "ready_ms": item.ready_ms,
            "onset_ms": item.voice_start_ms,
            "end_ms": item.voice_end_ms,
            "asr_ms": asr_ms,
            "reused": reuse,
            "draft_mt_ms": draft_mt_ms,
            "mt_ms": mt_ms,
            "cues": len(completed),
            "first_s": (first if first is not None else done) if completed else None,
            "final_s": done if completed else None,
        }
        first = last_emit = None
        asr_ms = draft_mt_ms = 0.0
        index += 1
