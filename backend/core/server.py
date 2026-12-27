"""Startup discovery for the configured OpenAI-compatible server."""

import os

import httpx
from loguru import logger

from core.config import settings


def read_props(url):
    try:
        response = httpx.get(url + "/props", timeout=2)
        response.raise_for_status()
        props = response.json()
        if not isinstance(props, dict):
            return {}
        size = props.get("default_generation_settings", {}).get("n_ctx")
        if size != settings.LLM_CONTEXT_TOKENS:
            logger.warning(
                "Server n_ctx={} differs from LLM_CONTEXT_TOKENS={}",
                size,
                settings.LLM_CONTEXT_TOKENS,
            )
        return props
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        logger.warning("Unable to check llama-server context at startup")
        return {}


def vision_enabled(props):
    override = os.environ.get("LENA_VISION")
    if override is not None:
        return override.strip().lower() in {"1", "yes", "true", "on"}
    vision = props.get("modalities", {}).get("vision")
    if isinstance(vision, bool):
        return vision
    return bool(settings.LENA_MMPROJ)
