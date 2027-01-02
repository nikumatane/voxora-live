"""One framed update per overlay event. Older installed helpers still read text."""

import json
import os
import re

from voxora_core import LiveRecognition

from .continuation import unfinished


def leading_clause(text: str) -> str:
    """Limit speculation at the end of growing speech, preserving decimals."""
    boundary = re.search(r"[，。！？；…]|[.,!?;](?=\s|$)", text)
    if not boundary:
        return text
    return text[: boundary.end()].rstrip(",，;；…").strip()


def draft_source(recognition: LiveRecognition) -> str:
    """Use only the first clause. Never guess a unit or a word in progress."""
    if not recognition.fragments:
        return ""
    text = leading_clause(recognition.fragments[0][2])
    return english_clause(text) if recognition.language == "en" else text


def english_clause(text: str) -> str:
    # A cut word such as "tele..." can become a convincing but wrong
    # noun. Keep any earlier complete clause, otherwise wait for more.
    if text.endswith("..."):
        return ""
    text = text.rstrip(".…")
    # Masked word fragments frequently come from unfinished consonants.
    # Wait for a full decode. Never rewrite the recognized final words.
    if len(text.split()) < 3 or "**" in text or unfinished(text):
        return ""
    if re.search(r"(?:\b[a-z]|[-–—]|\d(?:st|nd|rd|th)?)$", text, re.IGNORECASE):
        return ""
    return text


def extension_source(prefix: str, expanded: str) -> str:
    """Append only a confirmed second clause, never a rewritten hypothesis."""
    if not expanded.casefold().startswith(prefix.casefold() + " "):
        return ""
    left, _, right = prefix.partition(" and ")
    if not right or len(expanded.split()) - len(prefix.split()) < 3:
        return ""
    return expanded[len(left) + 1 :]


class Overlay:
    def __init__(self, pipe):
        self.pipe = pipe
        self.structured = os.environ.get("VOXORA_OVERLAY_V2") == "1"
        self.per_cue = False
        if self.structured:
            style = json.loads(os.environ.get("VOXORA_CAPTION_APPEARANCE", "{}"))
            self.per_cue = style.get("layout") in ("bubbles", "reading")
        self.index = 0

    def show(self, sentence, target, source="", *, phase="final"):
        target = " ".join(target.splitlines())
        source = " ".join(source.splitlines())
        if self.structured:
            line = json.dumps(
                {"id": sentence, "phase": phase, "target": target, "source": source},
                ensure_ascii=False,
            )
        else:
            line = target
            if source and source != target:
                line = source + "\u2028" + line
            if phase == "draft":
                line = "≈ " + line
        if line:
            self.index += 1
        self.pipe.write((line + "\n").encode())
        self.pipe.flush()
