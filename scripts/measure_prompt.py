"""Measure actual wire schemas with a local tokenizer, or estimate offline."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


def measure(offline):
    import asyncio

    from agent import planning
    from agent.orchestrator import Orchestrator, skill_registry
    from core import tokens

    bot = Orchestrator()
    try:
        url = None if offline else bot.server_url
        tools = skill_registry.get_all_tools()
        print("System", tokens.count(bot.stable_system_prompt, url))
        print("Template tool overhead", bot.schema_tokens)
        print("Tools", len(tools), tokens.count(tokens.schema_json(tools), url))
        for skill, count in tokens.breakdown(skill_registry, tools, url).items():
            print(skill, count)
        query = "Reply with just the word blue."
        bot.short_memory.add("user", query)
        messages, _ = asyncio.run(bot._build_messages(query))
        if bot.tool_selection == "keyword":
            tools = planning.keyword_tools(skill_registry, tools, query, planning.complex_request(query))
        elif bot.tool_selection == "llm":
            tools = bot._choose_tools(tools, messages, query, planning.complex_request(query))
        print("Typical exposed tools", len(tools), tokens.count(tokens.schema_json(tools), url))
        print(
            "Typical turn JSON",
            tokens.count(tokens.schema_json([messages, tools]), url),
        )
        print("Session", bot.tool_selection)
    finally:
        asyncio.run(bot.client.close())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(LENA_DATA_DIR=tmp, ENABLE_RAG="false")
        if args.offline:
            os.environ["LLAMA_BASE_URL"] = "http://127.0.0.1:1/v1"
        measure(args.offline)
