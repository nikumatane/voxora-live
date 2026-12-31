"""One framed update per overlay event. Older installed helpers still read text."""

import json
import os
import re


def leading_clause(text: str) -> str:
    """Limit speculation at the end of growing speech, preserving decimals."""
    boundary = re.search(r"[，。！？；…]|[.,!?;](?=\s|$)", text)
    if not boundary:
        return text
    return text[: boundary.end()].rstrip(",，;；…").strip()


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
