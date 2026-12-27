"""Constrained one-shot repair of malformed tool-call arguments.

When the model emits a tool call whose arguments are not valid JSON
(truncation, stray prose, wrong nesting), steering the whole agent loop
to retry wastes a round trip. Instead we re-ask for just that one call's
arguments with a server-constrained JSON response format; llama.cpp
compiles its own grammar from the response schema, so no hand-written
GBNF is needed. The repair is bounded: at most one small call per
format level, and failure simply falls back to the normal steering path.
"""
from __future__ import annotations

import json

MAX_RAW_CHARS = 4000


def extract_json_object(text):
    """Best-effort extraction of one JSON object from a model reply."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text[:4].lower() == "json":
            text = text[4:]
        text = text.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    while start != -1:
        depth, in_string, escape = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = not in_string
            elif in_string:
                continue
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(text[start:i + 1])
                    except ValueError:
                        break
                    if isinstance(parsed, dict):
                        return parsed
                    break
        start = text.find("{", start + 1)
    return None


def build_repair_messages(tool_name, schema, raw):
    """Messages asking for corrected JSON arguments for exactly one call."""
    schema = schema if isinstance(schema, dict) else {}
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    names = ", ".join(list(properties)[:12]) or "none"
    required_text = ", ".join(map(str, required)) or "none"
    raw = str(raw)[:MAX_RAW_CHARS]
    return [
        {"role": "system", "content":
            "You repair tool-call arguments. Reply with a single JSON object "
            "and nothing else: no prose, no markdown, no code fences. "
            f"Allowed keys: {names}. Required keys: {required_text}."},
        {"role": "user", "content":
            f'The tool call "{tool_name}" produced invalid arguments:\n{raw}\n\n'
            "Reply with the corrected JSON object for this call, preserving the "
            'intended values. If the intent is unrecoverable, reply {}.'},
    ]


def response_formats(schema):
    """Escalating response formats: strict schema, plain JSON mode, unconstrained."""
    formats = []
    if isinstance(schema, dict) and schema.get("properties"):
        formats.append({"type": "json_schema", "json_schema": {
            "name": "tool_arguments", "strict": True, "schema": schema}})
    formats.append({"type": "json_object"})
    formats.append(None)
    return formats
