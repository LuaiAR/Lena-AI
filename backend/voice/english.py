"""English speech boundaries and local transcript gating."""

import re
import time


def voice_request(text):
    """Format only the model-facing copy. History and tool selection retain user words."""
    if not re.search(r"[\u0600-\u06ff]", text):
        return text
    return (
        text
        + "\n\n[Voice output preference: Reply in English ONLY. Use English words and Latin letters. Do not repeat the request.]"
    )


def spoken_prompt(system):
    """Keep persona and tool policy intact; change only the voice reply language."""
    return system.replace(
        "Match the user's language and level of detail.",
        "Match the user's level of detail.",
    ).replace(
        "Match the user's language and keep internal reasoning private.",
        "Keep internal reasoning private.",
    ) + (
        "\nVoice conversation. Understand Arabic, English and code-switching within the same sentence. "
        "Always reply out loud in natural English only, even when addressed in Arabic. "
        "Answer the request directly. Don't repeat or translate the question aloud. "
        "Preserve original names and values in tool arguments."
    )


class WakeGate:
    def __init__(self, enabled=False, clock=time.monotonic):
        self.enabled = enabled
        self.clock = clock
        self.reset()

    def reset(self):
        self.until = 0

    def accept(self, transcript, started=None):
        text = transcript.strip()
        if not self.enabled:
            return text
        match = re.match(
            r"^(?:hey|هي|هاي|يا)[\s,،]+(?:lena|لينا)\b[\s,،.:!?؟\u2014-]*",
            text,
            re.IGNORECASE,
        )
        if match:
            text = text[match.end() :].strip()
            self.until = 0 if text else self.clock() + 8
            return text
        if self.until and (self.clock() if started is None else started) < self.until:
            self.reset()
            return text
        self.reset()
        return ""


ABBREV = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof|St|e\.g|i\.e)\.$", re.IGNORECASE)


def chunks(text, limit=220):
    """Keep names, decimals and short clauses together, cap lengthy synthesis calls."""
    parts = re.split(r"(?<=[.!?])\s+", text)
    pending = ""
    for part in parts:
        pending = (pending + " " + part).strip()
        if ABBREV.search(pending):
            continue
        while len(pending) > limit:
            cut = max(pending.rfind(mark, 0, limit) for mark in (", ", "; ", ": ")) + 1
            if cut < limit // 2:
                cut = pending.rfind(" ", 0, limit + 1)
            if cut <= 0:
                cut = limit
            yield pending[:cut].strip()
            pending = pending[cut:].strip()
        if pending:
            yield pending
        pending = ""
    if pending:
        yield pending


class SentenceStreamer:
    def __init__(self):
        self.pending = ""
        self.first = True

    def feed(self, delta: str) -> list[str]:
        self.pending += delta
        self.pending = re.sub(r"```.*?```", " ", self.pending, flags=re.DOTALL)
        ready = []
        while safe := self.pending.split("```", 1)[0]:
            end = None
            for match in re.finditer(r'[,;]|[.!?]["\u201d]?(?=\s|$)', safe):
                prefix = safe[: match.end()]
                if match[0] in ",;" and (not self.first or len(prefix.strip()) < 40):
                    continue
                if ABBREV.search(prefix) or (
                    len(prefix) == len(safe) and re.search(r"\d\.$", prefix)
                ):
                    continue
                end = match.end()
                break
            if (end or len(safe)) > 175:
                end = safe.rfind(" ", 0, 176)
                if end <= 0:
                    end = 175
            if not end:
                break
            part = safe[:end].strip()
            self.pending = self.pending[end:].lstrip()
            if part:
                ready.append(part)
                self.first = False
        return ready

    def flush(self) -> list[str]:
        rest = self.pending.split("```", 1)[0]
        self.pending = ""
        return list(chunks(rest, limit=175))
