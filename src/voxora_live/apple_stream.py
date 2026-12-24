"""Causal Mandarin caption boundaries over SpeechTranscriber's cumulative updates."""

from difflib import SequenceMatcher
from os.path import commonprefix

_STOP = "。！？!?；;"
_PAUSE = "，,：:"
_TRIM = _STOP + _PAUSE + " \n\t"


def _cursor(old, new, consumed):
    """Map a published boundary through an insertion/deletion in an Apple rewrite."""
    if old[:consumed].startswith(new):
        return len(new)
    if new.startswith(old[:consumed]):
        return consumed
    for kind, i, j, a, b in SequenceMatcher(
        None, old, new, autojunk=False
    ).get_opcodes():
        if i < consumed <= j:
            if kind == "equal" or consumed < j or (kind == "replace" and j == len(old)):
                return min(b, a + consumed - i)
            return b
    return 0


def _boundary(text, quality):
    count = 0
    for i, char in enumerate(text):
        count += char.isalnum()
        if char in _STOP and count >= (4 if quality else 2):
            return i + 1, "stop"
        if char in _PAUSE and count >= (12 if quality else 6):
            if char in ",:" and text[i - 1].isdigit():
                continue
            return i + 1, "pause"
        # Avoid splitting an amount or English name embedded in Mandarin.
        if count >= (30 if quality else 20) and not char.isascii() and char.isalpha():
            return i + 1, "length"
    return None, None


class AppleSegmenter:
    """Emit at most one draft per caption. Published caption indices never move.

    Times refer to the recognizer's coarse range, not word alignments. Each
    event's at_ms is the wall time of the update that triggered publication.
    """

    def __init__(self, profile):
        if profile not in ("fast", "quality"):
            raise ValueError("expected fast or quality")
        self.quality = profile == "quality"
        self.index = 1
        self._reset()

    def _reset(self):
        self.old = self.suffix = self.prior = ""
        self.used = 0
        self.start = self.frame = self.last_word = None
        self.drafted = False

    def feed(self, row):
        """Accept one update from benchmark-apple --include-text."""
        text = row["text"]
        audio = round(row["end_ms"])
        final = row["is_final"]
        if self.start is None:
            self.start = round(row["start_ms"])
        if self.frame != audio:
            self.prior = self.suffix
            self.frame = audio

        def emit(state, content, reason):
            end = min(audio, self.last_word or audio)
            # A single acoustic update may contain multiple sentences. Share
            # the reported paragraph interval when no finer timing is available.
            start = self.start if self.start < end else round(row["start_ms"])
            return {
                "index": self.index,
                "state": state,
                "text": content,
                "start_ms": start,
                "end_ms": end,
                "audio_ms": audio,
                "at_ms": row["wall_ms"],
                "reason": reason,
            }

        # Ignore punctuation changes when tracking text already sent to translation.
        positions = [i for i, c in enumerate(text) if c.isalnum()]
        key = "".join(text[i] for i in positions)
        # Align to the last published snapshot. A transient duplicate during
        # token streaming must not permanently move the cursor.
        used = _cursor(self.old, key, self.used)
        tail = text[positions[used] :] if used < len(key) else ""
        if tail and tail.rstrip(_TRIM) != self.suffix.rstrip(_TRIM):
            self.last_word = audio
        while tail:
            cut, reason = _boundary(tail, self.quality)
            if not cut and not final:
                break
            part = tail[:cut].strip()
            event = emit("final", part, reason or "apple")
            yield event
            used += sum(c.isalnum() for c in part)
            self.old, self.used = key, used
            self.start = event["end_ms"]
            self.index += 1
            self.prior = ""
            self.drafted = False
            tail = tail[cut:].lstrip(_TRIM) if cut else ""
            if not any(c.isalnum() for c in tail):
                tail = ""

        self.suffix = tail
        if final:
            if self.drafted:
                yield emit("clear", "", "retracted")
                self.index += 1
            self._reset()
        elif not self.drafted and tail:
            # Multiple tokens in the same audio batch do not confirm each other.
            proposal = commonprefix((self.prior, tail)) if self.quality else tail
            if sum(c.isalnum() for c in proposal) >= 4:
                yield emit(
                    "draft", proposal.strip(), "agreement" if self.quality else "early"
                )
                self.drafted = True
