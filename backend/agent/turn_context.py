"""Request-local prompt data, never persisted into conversation history."""

import re

CLOCK = re.compile(
    r"\b(?:today|tomorrow|tonight|yesterday|now|date|time|schedule|remind|deadline|"
    r"week|month|year|o['\u2019]clock)\b|(?<![a-z])[ap]\.m\.",
    re.IGNORECASE,
)


class TurnContext:
    ORDER = (
        "desktop",
        "notes",
        "commitments",
        "user_facts",
        "tasks",
        "experience",
        "computed",
        "sequence",
        "procedure",
        "feedback",
        "planning",
        "plan_only",
        "verification",
        "recovery",
        "summary",
        "clock",
    )

    def __init__(self):
        self.items = {}

    def add(self, label, text):
        if text:
            self.items[label] = text.strip()
        else:
            self.items.pop(label, None)

    def render(self) -> str:
        order = {label: n for n, label in enumerate(self.ORDER)}
        keys = sorted(self.items, key=lambda k: (order.get(k, len(order)), k))
        body = "\n".join(self.items[key] for key in keys)
        return "[context]\n" + body + "\n[/context]\nCurrent user request:\n"
