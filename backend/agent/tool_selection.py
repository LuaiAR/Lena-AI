"""Tool schema selection under a per-turn context budget."""
import json

from loguru import logger

from agent import planning
from core import tokens


def choose_tools(skill_registry, full_tools, messages, user_input, complex_goal):
    """Offer every schema when it fits; otherwise narrow with local keyword routing (no extra LLM call)."""
    if not isinstance(full_tools, list) or not full_tools:
        return []
    context_budget = tokens.context_chars()
    fixed_size = len(json.dumps([messages[0], messages[-1]], ensure_ascii=False, default=str))
    # Preserve the previous schema budget as context grows. Leave extra room for history.
    budget = max(0, min(12000, tokens.context_chars(.42),
                        context_budget - fixed_size - 1500))
    if len(json.dumps(full_tools, ensure_ascii=False)) <= budget:
        return full_tools
    by_name = {t["function"]["name"]: t for t in full_tools}
    try:
        candidates = planning.route(skill_registry, full_tools, user_input, complex_goal)
    except Exception as exc:
        logger.warning("Advisory tool routing unavailable; offering all tools: {}", exc)
        candidates = full_tools
    selected = []
    size = 2  # JSON list brackets
    for candidate in candidates:
        tool = by_name.get(candidate["function"]["name"])
        if tool is None:
            continue
        cost = len(json.dumps(tool, ensure_ascii=False)) + (2 if selected else 0)
        if size + cost <= budget:
            selected.append(tool)
            size += cost
    return selected or full_tools
