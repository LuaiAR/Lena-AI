from typing import Literal

from core.config import settings


def llm_options(mode: Literal["chat", "tools", "thinking"]) -> dict:
    preset, limit = {
        "chat": (settings.LLM_SAMPLING_CHAT, settings.LLM_MAX_TOKENS),
        "tools": (settings.LLM_SAMPLING_TOOLS, settings.LLM_TOOL_MAX_TOKENS),
        "thinking": (settings.LLM_SAMPLING_THINKING, settings.LLM_THINKING_MAX_TOKENS),
    }[mode]
    return {
        "temperature": preset["temperature"],
        "top_p": preset["top_p"],
        "presence_penalty": preset["presence_penalty"],
        "max_tokens": limit,
        "extra_body": {
            "top_k": preset["top_k"],
            "min_p": preset["min_p"],
            "chat_template_kwargs": {"enable_thinking": mode == "thinking"},
        },
    }
