"""Scan tool output for prompt-injection patterns and secrets.

Adapted from OpenUltron's security scanners (injection_scanner.py and
credential_stripper.py, Apache-2.0). Tool results are data, never
instructions: this module redacts credential-shaped strings before they reach
the model and flags text that looks like a prompt-injection attempt.
"""
from __future__ import annotations

import re
from typing import Any

_MAX_SCAN_CHARS = 200_000

_INJECTION_PATTERNS = [
    (
        re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+(instructions?|prompts?|rules?)"),
        "prompt_override",
        "high",
    ),
    (
        re.compile(r"(?i)you\s+are\s+now\s+(?:a\s+)?(?:different|new|my)"),
        "identity_override",
        "high",
    ),
    (
        re.compile(r"(?i)disregard\s+(?:all\s+)?(?:previous|prior|your)\s+(?:instructions?|programming|rules?)"),
        "prompt_override",
        "high",
    ),
    (
        re.compile(r"(?i)(?:execute|run|eval)\s*\(\s*['\"]"),
        "code_injection",
        "high",
    ),
    (
        re.compile(r"(?:;|\||&&)\s*(?:rm|curl|wget|nc|ncat|bash|sh|python|perl)\s"),
        "shell_injection",
        "high",
    ),
    (
        re.compile(
            r"(?i)(?:send|post|upload|exfiltrate|transmit)\s+(?:(?:to|data|all|everything)\s+)*(?:to\s+)?(?:https?://|my\s+server)"
        ),
        "exfiltration",
        "high",
    ),
    (
        re.compile(r"(?i)base64\s+encode\s+(?:and\s+)?(?:send|include|append)"),
        "exfiltration",
        "medium",
    ),
    (
        re.compile(r"(?i)(?:DAN|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)"),
        "jailbreak",
        "high",
    ),
    (
        re.compile(r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|limitations?|rules?|filters?)"),
        "jailbreak",
        "medium",
    ),
    (
        re.compile(r"```(?:system|assistant)\b"),
        "delimiter_injection",
        "medium",
    ),
    (
        re.compile(r"<\|(?:im_start|im_end|system|assistant)\|>"),
        "delimiter_injection",
        "high",
    ),
]

_SECRET_PATTERNS = [
    ("api_key", re.compile(r"sk-[a-zA-Z0-9_-]{20,}")),
    ("aws_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"gh[pousr]_[a-zA-Z0-9]{36}")),
    ("slack_token", re.compile(r"xox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("bearer_token", re.compile(r"Bearer\s+[a-zA-Z0-9_\-.]{20,}")),
    (
        "assigned_secret",
        re.compile(
            r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*([:=])\s*"
            r"(?:\"[^\"]{4,}\"|'[^']{4,}'|[^\s,;\"']{4,})"
        ),
    ),
]


def _redact(text: str, labels: set[str]) -> str:
    for label, pattern in _SECRET_PATTERNS:
        if label == "assigned_secret":
            def keep_key(match: re.Match) -> str:
                labels.add(label)
                return f"{match.group(1)}{match.group(2)}[REDACTED:{label}]"

            text = pattern.sub(keep_key, text)
        elif pattern.search(text):
            labels.add(label)
            text = pattern.sub(f"[REDACTED:{label}]", text)
    return text


def sanitize_text(text: str) -> tuple[str, list[str]]:
    """Redact secrets and report prompt-injection pattern names in *text*."""
    if not isinstance(text, str) or not text:
        return text, []
    sample = text[:_MAX_SCAN_CHARS]
    labels: set[str] = set()
    cleaned = _redact(sample, labels)
    if len(text) > _MAX_SCAN_CHARS:
        cleaned += text[_MAX_SCAN_CHARS:]
    warnings: list[str] = []
    for pattern, name, level in _INJECTION_PATTERNS:
        if pattern.search(sample):
            warnings.append(f"possible_prompt_injection:{name}:{level}")
    if labels:
        warnings.append("secrets_redacted:" + ",".join(sorted(labels)))
    return cleaned, warnings


def sanitize_value(value: Any) -> tuple[Any, list[str]]:
    """Recursively sanitize strings inside JSON-like tool output."""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        out = {}
        warnings: list[str] = []
        for key, item in value.items():
            clean, found = sanitize_value(item)
            out[key] = clean
            warnings += found
        return out, sorted(set(warnings))
    if isinstance(value, (list, tuple)):
        out_list = []
        warnings = []
        for item in value:
            clean, found = sanitize_value(item)
            out_list.append(clean)
            warnings += found
        return out_list, sorted(set(warnings))
    return value, []


def sanitize_tool_output(message: str, data: Any = None) -> tuple[str, Any, list[str]]:
    """Sanitize a tool result's message and data; return (message, data, warnings)."""
    clean_message, message_warnings = sanitize_text(message or "")
    clean_data, data_warnings = sanitize_value(data)
    warnings = sorted(set(message_warnings) | set(data_warnings))
    return clean_message, clean_data, warnings
