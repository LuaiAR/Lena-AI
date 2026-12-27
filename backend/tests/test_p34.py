"""p34: capability answers must be grounded in the registered tool list.

The 9B brain used to answer capability questions from memory: it confabulated
refusals ("I can't see your screen, Windows privacy") even though
analyze_screen is registered. The prompts must ground capability answers in
the tool list and forbid invented policy reasons, while still keeping
"a capability question is not a command to execute" so questions do not
trigger unrequested tool runs.

From backend: python -B -m unittest discover -s tests -p test_p34.py
"""
import unittest

from agent.orchestrator import OPERATIONAL_RULES
from core.config import PERSONA_PROMPT, build_system_prefix


class CapabilityTruthPrompts(unittest.TestCase):
    def test_operational_rules_ground_capability_answers(self):
        rules = OPERATIONAL_RULES
        # Capability questions still are not commands to execute.
        self.assertIn("not commands to execute", rules)
        # ...but answers must be grounded in registered tools only.
        self.assertIn("registered tools only", rules)
        # A matching tool means "yes, I can" - the analyze_screen example is
        # the concrete regression case.
        self.assertIn("analyze_screen", rules)
        self.assertIn("say you can", rules)
        # Invented refusals are explicitly banned.
        self.assertIn("Never invent", rules)

    def test_persona_grounds_capability_answers_too(self):
        self.assertIn("registered tools only", PERSONA_PROMPT)
        self.assertIn("instead of claiming you cannot", PERSONA_PROMPT)
        # The old unqualified veto is gone.
        self.assertNotIn(
            "Do not treat a question about your capabilities as an instruction to act.",
            PERSONA_PROMPT,
        )

    def test_stable_prefix_contains_rules_and_stays_small(self):
        prefix = build_system_prefix("lena-brain", "http://127.0.0.1:8080/v1")
        stable = f"{prefix}\n{OPERATIONAL_RULES}"
        self.assertIn("registered tools only", stable)
        # KV-cache budget: the stable prefix stays near the persona's
        # 300-word guard even with the extra rule words.
        self.assertLess(len(prefix.split()), 340)
        self.assertLess(len(stable.split()), 480)

    def test_rules_do_not_encourage_running_tools_for_pure_questions(self):
        # Guard the other side: questions must not become commands.
        self.assertIn("not commands to execute", OPERATIONAL_RULES)


if __name__ == "__main__":
    unittest.main()