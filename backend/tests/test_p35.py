"""p35: the compact capability inventory lives in the stable system prompt.

Guards the fix for confabulated capability answers: the model must see the
real registered tool list (analyze_screen and friends) instead of guessing.
"""
import sys
from pathlib import Path

import pytest
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skills.base import BaseSkill, SkillResult, SkillResultStatus

INVENTORY_MARKER = "Runtime capability inventory"


class DemoSkill(BaseSkill):
    name = "demo_probe"
    description = "Test skill for the capability inventory"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [{
            "type": "function",
            "function": {
                "name": "demo_probe_tool",
                "description": "A probe tool used only by tests.",
                "parameters": {"type": "object", "properties": {}},
            },
        }]

    async def execute(self, tool_name: str, arguments: Dict[str, Any]) -> SkillResult:
        return SkillResult(status=SkillResultStatus.SUCCESS, message="ok")


def test_inventory_in_stable_prompt(brain):
    prompt = brain.stable_system_prompt
    assert INVENTORY_MARKER in prompt, "compact inventory must be part of the stable prompt"
    assert "analyze_screen" in prompt
    assert "read_file" in prompt
    # The inventory comes after the persona/rules prefix, not before it.
    assert prompt.startswith(brain._stable_prefix)


def test_inventory_bounded_size(brain):
    extra = len(brain.stable_system_prompt.split()) - len(brain._stable_prefix.split())
    # The compact inventory must stay small enough to never crowd the prompt.
    assert 0 < extra < 900, f"inventory adds {extra} words"


def test_inventory_stable_between_turns(brain):
    first = brain.stable_system_prompt
    # Two consecutive refreshes with an unchanged registry keep the exact text.
    brain._refresh_capabilities()
    brain._refresh_capabilities()
    assert brain.stable_system_prompt == first


@pytest.mark.asyncio
async def test_registry_change_refreshes_prompt(brain):
    from agent import orchestrator
    before = brain.stable_system_prompt
    assert "demo_probe_tool" not in before
    reg = orchestrator.skill_registry
    reg.register(DemoSkill())
    try:
        brain._refresh_capabilities()
        after = brain.stable_system_prompt
        assert "demo_probe_tool" in after
        # Only the inventory tail changed; the persona/rules prefix is intact.
        assert after.startswith(brain._stable_prefix)
        assert before.startswith(brain._stable_prefix)
        # Same tool set again -> no needless churn, still identical text.
        again = after
        brain._refresh_capabilities()
        assert brain.stable_system_prompt == again
    finally:
        reg._skills.pop("demo_probe", None)
        reg._tool_to_skill.pop("demo_probe_tool", None)
        brain._refresh_capabilities()


def test_capability_profile_matches_prompt_tail(brain):
    profile = brain._capability_profile()
    assert profile and profile in brain.stable_system_prompt
    # Cached between calls with no registry change.
    assert brain._capability_profile() == profile


@pytest.mark.asyncio
async def test_session_summary_survives_capability_refresh(brain):
    """Regression: refreshing the capability tail must keep prior-session continuity."""
    from agent import orchestrator

    original = brain._session_summary
    brain._session_summary = "SESSION SUMMARY: continuity marker"
    brain.stable_system_prompt = f"{brain._stable_prefix}\n\n---\n\n{brain._session_summary}"
    reg = orchestrator.skill_registry
    reg.register(DemoSkill())
    try:
        brain._refresh_capabilities()
        prompt = brain.stable_system_prompt
        assert "SESSION SUMMARY: continuity marker" in prompt
        assert "demo_probe_tool" in prompt
        assert prompt.startswith(brain._stable_prefix)
    finally:
        reg._skills.pop("demo_probe", None)
        reg._tool_to_skill.pop("demo_probe_tool", None)
        brain._session_summary = original
        brain._refresh_capabilities()


@pytest.mark.asyncio
async def test_build_messages_uses_inventory(brain):
    messages, _ = await brain._build_messages("can you see my screen?")
    assert messages[0]["role"] == "system"
    assert INVENTORY_MARKER in messages[0]["content"]
    assert "analyze_screen" in messages[0]["content"]
