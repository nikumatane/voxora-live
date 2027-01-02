"""Provisional captions, scoped to a single uncommitted audio window."""

import re
from time import monotonic_ns

from .overlay import draft_source, english_clause, extension_source, leading_clause
from .speech import Phrase
from .stream import speech_level
from .timing import DraftTiming

SPECULATIVE = {"early", "grow", "refine", "draft", "extend", "preview"}
_OPEN_END = re.compile(
    r"\s+(?:how|what|where|when|who|why|which|just|that|if|so)$", re.IGNORECASE
)


def early_source(recognition):
    """Withhold uncertain quantities, short fragments and incomplete words."""
    if recognition.language != "en" or not recognition.fragments:
        return ""
    raw = leading_clause(recognition.fragments[0][2])
    if re.search(r"\d", raw):
        return ""
    text = _OPEN_END.sub("", raw.rstrip("."))
    if len(text.split()) >= 5 and text.lower().endswith((" about", " with", " for")):
        text = text.rsplit(" ", 1)[0]
    if raw.endswith("..."):
        return ""
    text = english_clause(text)
    return text if len(text.split()) >= 4 else ""


def continued_clause(first, text):
    """Require a whole-word match and an explicit link between clauses."""
    if not text.casefold().startswith(first.casefold() + " "):
        return ""
    suffix = text[len(first) + 1 :]
    if len(suffix.split()) < 4 or not re.match(
        r"(?:and|but|because|while|so)\b", suffix, re.IGNORECASE
    ):
        return ""
    return suffix


class LivePreview:
    def __init__(self, pipeline, panel, bilingual, revision):
        self.pipeline = pipeline
        self.panel = panel
        self.bilingual = bilingual
        self.revision = revision
        self.index = 1
        self.reset()

    def reset(self):
        self.offset = None
        self.draft_id = self.index
        self.timing = DraftTiming()
        self.visible = ""
        self.source = ""
        self.extension = None
        self.anchor = None
        self.shortened = False

    def show(self, text, source, *, streamed=False, refine=False):
        if not text or text == self.visible:
            return
        if self.visible and not text.startswith(self.visible):
            # A relative clause can insert words inside the Chinese tail.
            # Keep the first clause and accept only a longer tail with a
            # shared opening and ending, after reconfirming the original source.
            if not refine or len(text) < len(self.visible) + 3:
                return
            left = len(self.anchor[1]) + 3
            if text[:left] != self.visible[:left] or text[-2:] != self.visible[-2:]:
                return
        self.panel.show(
            self.draft_id,
            text,
            source if self.bilingual and source != text else "",
            phase="draft",
        )
        self.visible = text
        self.source = source
        self.timing.writes.append(monotonic_ns())
        if streamed:
            self.timing.streamed += 1

    def stream(self, source):
        """Coalesce tokens. Publish only growth at a safe clause boundary."""

        def update(text):
            if (
                self.timing.writes
                and monotonic_ns() - self.timing.writes[-1] < 120_000_000
            ):
                return
            if not text.endswith(("，", "；")):
                return
            candidate = text.rstrip("，；")
            if len(candidate) - len(self.visible) >= 5 and not candidate[-1].isdigit():
                self.show(candidate, source, streamed=True)

        return update

    def final_callback(self, result):
        if (
            self.pipeline.target == "zh"
            and result.language == "en"
            and len(result.fragments) == 1
            and self.visible
            and self.draft_id == self.index
            and not (self.revision and self.revision.joined)
        ):
            source = result.fragments[0][2]
            if len(source.split()) >= 10 and source.casefold().startswith(
                self.source.casefold()
            ):
                return self.stream(source)
        return None

    def read(self, item):
        start = monotonic_ns()
        result = self.pipeline.recognize_live(
            speech_level(item.pcm), item.offset_ms, draft=True
        )
        self.timing.asr_ms += (monotonic_ns() - start) / 1e6
        return result

    def translate(self, source):
        start = monotonic_ns()
        text = self.pipeline.translate_text(source)
        self.timing.mt_ms += (monotonic_ns() - start) / 1e6
        return text

    def expand_early(self, item):
        refine = item.reason == "refine"
        if not self.timing.early or refine != bool(self.anchor):
            return
        if self.visible.endswith(("？", "！")) or self.extension or self.shortened:
            return
        result = self.read(item)
        if result.language != "en":
            return
        source = draft_source(result)
        if not source.casefold().startswith(self.source.casefold() + " "):
            return
        first, stem = self.anchor or (self.source, self.visible)
        suffix = continued_clause(first, source)
        if not suffix or re.search(r"\d", suffix):
            return
        if refine and len(source.split()) < len(self.source.split()) + 3:
            return
        extra = leading_clause(self.translate(suffix)).rstrip("。")
        if extra:
            self.anchor = first, stem
            self.show(stem + "，" + extra, source, refine=refine)

    def grow(self, item):
        if not self.extension:
            return
        prefix = self.extension
        self.extension = None
        result = self.read(item)
        if result.language != "en":
            return
        source = draft_source(result)
        suffix = extension_source(prefix, source)
        if suffix:
            stem = self.visible + "，"
            extra = leading_clause(self.translate(suffix))
            if extra:
                self.show(stem + extra, source)

    def begin(self, item):
        early = item.reason == "early"
        adjacent = self.revision and self.revision.adjacent(item)
        if self.visible:
            # A clipped lead (for example, a verb before its object) must
            # not displace the usual, more informative first preview.
            if self.shortened and not early:
                self.shortened = False
                result = self.read(item)
                source = draft_source(result)
                if result.language == "en" and source.casefold().startswith(
                    self.source.casefold() + " "
                ):
                    self.show(leading_clause(self.translate(source)), source)
            return
        if early and (adjacent or self.pipeline.target != "zh"):
            return
        result = self.read(item)
        source = early_source(result) if early else draft_source(result)
        if not source:
            return
        combined = None
        if adjacent:
            self.draft_id = self.index - 1
            if result.language == "en":
                combined = self.revision.combine(item, result.fragments[0][1], source)
                if combined:
                    source = combined[2]
        target = source
        if result.language != self.pipeline.target:
            target = self.translate(source)
            if not combined:
                first = leading_clause(target)
                left, conjunction, _ = source.partition(" and ")
                if (
                    result.language == "en"
                    and self.pipeline.target == "zh"
                    and conjunction
                    and len(left.split()) >= 4
                    and target.startswith(first + "，")
                ):
                    self.extension = source
                    source = left
                target = first
        if early:
            target = target.rstrip("。")
            self.shortened = (
                leading_clause(result.fragments[0][2]).rstrip(".") != source
            )
        self.show(target, source)
        self.timing.early = early and bool(self.visible)

    def windows(self, phrases):
        for item in phrases:
            if not isinstance(item, Phrase):
                yield item
                self.index += 1
                self.reset()
                continue
            if self.offset is not None and item.offset_ms != self.offset:
                if self.visible:
                    self.panel.show(self.draft_id, "", phase="cancel")
                self.reset()
            self.offset = item.offset_ms
            if item.reason == "preview":
                yield item
                continue
            if item.reason in ("early", "draft"):
                self.begin(item)
                continue
            if item.reason in ("grow", "refine"):
                self.expand_early(item)
                continue
            if item.reason == "extend":
                self.grow(item)
                continue
            if item.timing:
                item.timing.draft = self.timing
            before = self.panel.index
            yield item
            if self.visible and self.panel.index == before:
                self.panel.show(self.draft_id, "", phase="cancel")
            self.index += 1
            self.reset()
        if self.visible:
            self.panel.show(self.draft_id, "", phase="cancel")
