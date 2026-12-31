"""Single-consumer, replace-in-place subtitles. Capture stays on a separate thread."""

from collections.abc import Callable, Iterable
from time import monotonic, monotonic_ns

from voxora_core import Pipeline

from .continuation import extend, unfinished
from .speech import Phrase
from .stream import speech_level


def progressive(
    session: Pipeline,
    events: Iterable[Phrase],
    publish: Callable[[int, str, str], None],
    *,
    clock: Callable[[], float] = monotonic,
    agreement: bool = False,
    dynamic: bool = False,
    confirmed: bool = False,
    details: bool = False,
    reconnect: bool = False,
):
    """Publish cumulative window text and yield one timing record per final window.

    `draft` is speculative. `partial` streams an already accepted recognition.
    A `revision` updates the preceding sentence during a joined decode.
    A window ends in `final` or `clear`. Only final text belongs in a transcript.
    With `details`, the caller also receives the final Phrase (including PCM)
    and recognized source. Never serialize those fields into timing logs.
    """
    carry = None
    previous_length = 0
    active_offset = None
    previous_end = 0
    index = 1
    proposal = None
    probe = None
    prefix = ""
    first = last_emit = None
    asr_ms = draft_mt_ms = 0.0
    for item in events:
        # A live queue can drop a final under sustained load. Tentative state
        # must not survive the move to a different audio window.
        if active_offset is not None and active_offset != item.offset_ms:
            if first is not None:
                publish(index, "clear", "")
                index += 1
            carry = None
            proposal = probe = first = last_emit = None
            prefix = ""
            asr_ms = draft_mt_ms = 0.0
        active_offset = item.offset_ms
        if (dynamic or confirmed) and item.reason == "draft" and prefix:
            continue
        timing = item.timing
        if timing:
            timing.start_ns = monotonic_ns()
        offset, pcm = extend(carry, item)
        joined = offset != item.offset_ms
        key = (offset, item.voice_end_ms)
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
                speech_level(pcm),
                offset,
                overlap_ms=max(0, previous_end - item.offset_ms),
                **({"timing": timing.inference} if timing else {}),
            )
            asr_ms += (clock() - begin) * 1000
        if item.reason == "preview":
            proposal = key, recognition
            continue
        draft = item.reason in ("draft", "probe")
        if draft and (dynamic or agreement or confirmed):
            from voxora_core.agreement import adaptive_prefix, stable_prefix

            # A dropped probe can never be replaced by one from another window.
            paired = probe is not None and probe[0] == item.offset_ms
            if item.reason == "draft" and not paired and not (dynamic or confirmed):
                continue
            source = (
                " ".join(s[2] for s in recognition.fragments)
                if dynamic or confirmed
                else ""
            )
            start = clock()
            text = " ".join(c.target_text for c in session.preview_live(recognition))
            draft_mt_ms += (clock() - start) * 1000
            if item.reason == "draft" and paired:
                if confirmed:
                    if stable_prefix(probe[2], source):
                        prefix = stable_prefix(probe[1], text).rstrip("。，！？,.!?…")
                elif dynamic:
                    prefix = adaptive_prefix(
                        probe[1],
                        text,
                        source_agrees=bool(stable_prefix(probe[2], source)),
                        retry=probe[3] == "draft",
                    )
                else:
                    prefix = stable_prefix(probe[1], text)
                if joined and len(prefix) < previous_length:
                    # Word order can change after the object arrives. Allow
                    # the full tentative wording only if both observations
                    # agree on a substantial lead in both languages.
                    agreed = stable_prefix(probe[1], text)
                    if (
                        len(agreed) >= 4
                        and stable_prefix(probe[2], source)
                        and len(text) * 3 >= previous_length * 2
                    ):
                        prefix = text
                    else:
                        prefix = ""
                if prefix:
                    publish(index, "revision" if joined else "draft", prefix)
                    first = last_emit = clock()
            probe = item.offset_ms, text, source, item.reason
            continue
        completed = []

        def update(
            text,
            index=index,
            draft=draft,
            completed=completed,
            prefix=prefix,
            joined=joined,
            previous_length=previous_length,
        ):
            nonlocal first, last_emit
            now = clock()
            if last_emit is not None and now - last_emit < 0.080:
                return
            if not completed and sum(c.isalnum() for c in text) < 2:
                return
            current = " ".join([*completed, text])
            # Re-decoding a longer thought streams the translation from its
            # first word. Don't replace a complete subtitle with a tiny prefix.
            if joined and len(current) < max(previous_length, len(prefix)):
                return
            if prefix.startswith(current):
                return
            state = "draft" if draft else "partial"
            publish(index, "revision" if joined else state, current)
            last_emit = clock()
            if first is None:
                first = last_emit

        translate = session.preview_live if draft else session.commit_live
        start = clock()
        for cue in translate(
            recognition,
            on_update=update,
            **({"timing": timing.inference} if timing else {}),
        ):
            completed.append(cue.target_text)
        mt_ms = (clock() - start) * 1000
        if draft:
            draft_mt_ms += mt_ms
            continue

        active_offset = proposal = probe = None
        prefix = ""
        previous_end = item.ready_ms
        if completed:
            publish(index, "final", " ".join(completed))
        elif first is not None:
            publish(index, "clear", "")
        done = clock()
        carry = None
        if (
            reconnect
            and completed
            and not joined
            and recognition.language == "en"
            and len(recognition.fragments) == 1
            and unfinished(recognition.fragments[0][2])
        ):
            carry = item
            previous_length = len(completed[0])
        row = {
            "index": index,
            "reason": item.reason,
            "offset_ms": item.offset_ms,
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
        if details:
            row["item"] = item
            row["joined"] = joined
            row["start_ms"] = offset
            row["source_text"] = " ".join(s[2] for s in recognition.fragments)
        yield row
        first = last_emit = None
        asr_ms = draft_mt_ms = 0.0
        index += 1
