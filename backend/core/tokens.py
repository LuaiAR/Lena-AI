"""Session-wide estimate used by routing, trimming and the HUD."""

import json

import httpx
from loguru import logger

from core.config import settings

CHARS_PER_TOKEN = settings.CHARS_PER_TOKEN
_calibrated = False


def context_chars(fraction=.85):
    """Reserve space for generation within the calibrated context window."""
    return int(settings.LLM_CONTEXT_TOKENS * CHARS_PER_TOKEN * fraction)


def calibrate(url, prompt, tools):
    global CHARS_PER_TOKEN, _calibrated
    if _calibrated or not settings.LLM_CALIBRATE_TOKENS:
        return
    content = prompt + json.dumps(tools, ensure_ascii=False)
    try:
        response = httpx.post(
            url + "/tokenize", json={"content": content}, timeout=3, trust_env=False
        )
        response.raise_for_status()
        ids = response.json()["tokens"]
        if isinstance(ids, list) and ids:
            CHARS_PER_TOKEN = len(content) / len(ids)
            _calibrated = True
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        logger.warning("Tokenizer unavailable, using configured token estimate")


def schema_json(tools):
    return json.dumps(tools, ensure_ascii=False, separators=(",", ":"))


def count(content, url=None):
    """Count via the loaded tokenizer when available, otherwise estimate offline."""
    if url:
        try:
            response = httpx.post(
                url + "/tokenize", json={"content": content}, timeout=3, trust_env=False
            )
            response.raise_for_status()
            ids = response.json()["tokens"]
            if isinstance(ids, list) and ids:
                return len(ids)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            logger.debug("Using character estimate for token count")
    return round(len(content) / CHARS_PER_TOKEN)


def schema_cost(tools, url=None):
    """Include template-inserted keys, whitespace and tool instructions when supported."""
    if url and tools:
        try:
            with httpx.Client(base_url=url, timeout=3, trust_env=False) as client:

                def measure(group):
                    body = {
                        "messages": [{"role": "user", "content": "Hello"}],
                        "tools": group,
                    }
                    prompt = (
                        client.post("/apply-template", json=body)
                        .raise_for_status()
                        .json()["prompt"]
                    )
                    ids = (
                        client.post("/tokenize", json={"content": prompt})
                        .raise_for_status()
                        .json()["tokens"]
                    )
                    return len(ids)

                delta = measure(tools) - measure([])
                if delta > 0:
                    return delta
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            logger.debug("Chat template measurement unavailable, counting schema JSON")
    return count(schema_json(tools), url)


def breakdown(registry, tools, url=None):
    groups = {}
    for spec in tools:
        owner = registry.get_skill_for_tool(spec["function"]["name"])
        groups.setdefault(owner.name, []).append(spec)
    if url:
        try:
            with httpx.Client(base_url=url, timeout=3, trust_env=False) as client:
                return {
                    name: len(
                        client.post("/tokenize", json={"content": schema_json(group)})
                        .raise_for_status()
                        .json()["tokens"]
                    )
                    for name, group in groups.items()
                }
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            logger.debug("Falling back to offline per-skill estimates")
    return {name: count(schema_json(group)) for name, group in groups.items()}
