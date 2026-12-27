"""Probe a running llama-server without executing any proposed tools."""

import argparse
import json
import os
import sys

import httpx


def check(base_url):
    root = base_url.rstrip("/").removesuffix("/v1")
    with httpx.Client(base_url=root, timeout=60, trust_env=False) as client:
        props = client.get("/props").raise_for_status().json()
        models = client.get("/v1/models").raise_for_status().json()["data"]
        alias = models[0]["id"]
        template = props.get("chat_template", "")
        native = "<function=" in template and "<parameter=" in template
        print(
            "Alias",
            alias,
            "n_ctx",
            props["default_generation_settings"]["n_ctx"],
            "vision/mmproj",
            props.get("modalities", {}).get("vision"),
            "template",
            "Qwen XML (Jinja)" if native else "unknown",
        )

        def request(prompt, **kwargs):
            response = client.post(
                "/v1/chat/completions",
                json={
                    "model": alias,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0,
                    "max_tokens": 512,
                    **kwargs,
                },
            )
            return response.raise_for_status().json()["choices"][0]["message"]

        msg = request(
            "Call get_time now. Do not guess the time.",
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "get_time",
                        "description": "Read current time",
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "additionalProperties": False,
                        },
                    },
                }
            ],
        )
        calls = msg.get("tool_calls") or []
        valid = False
        if len(calls) == 1:
            fn = calls[0]["function"]
            args = fn["arguments"]
            valid = (
                fn["name"] == "get_time"
                and (json.loads(args) if isinstance(args, str) else args) == {}
            )
        print("Structured get_time", valid)
        for flag in (True, False):
            msg = request(
                "What is 3 + 4? Reply with the number alone.",
                chat_template_kwargs={"enable_thinking": flag},
            )
            text = msg.get("content") or ""
            tags = any(tag in text.lower() for tag in ("<think>", "</think>"))
            reasoning = bool((msg.get("reasoning_content") or "").strip())
            print(
                "enable_thinking",
                flag,
                "<think> tags",
                tags,
                "reasoning_content",
                reasoning,
            )
            if not flag:
                valid = valid and bool(text.strip()) and not tags and not reasoning
        return valid


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--url", default=os.getenv("LLAMA_BASE_URL", "http://127.0.0.1:8080/v1")
    )
    try:
        sys.exit(0 if check(parser.parse_args().url) else 1)
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        sys.exit(f"Probe failed: {exc}")
