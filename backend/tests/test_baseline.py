import importlib
from pathlib import Path

import httpx


def test_imports(tmp_data_dir):
    from core.config import settings

    assert settings.DATA_DIR == tmp_data_dir
    root = Path(__file__).resolve().parents[1]
    for path in [
        root / "main.py",
        *root.glob("*/*.py"),
        *root.glob("skills/custom/*.py"),
    ]:
        if path.parent.name != "tests":
            importlib.import_module(
                ".".join(path.relative_to(root).with_suffix("").parts)
            )


def test_registry(brain, fake_llama):
    from agent.orchestrator import skill_registry

    assert not brain.long_memory._rag_enabled
    assert brain.llama_url == fake_llama.url + "/v1"
    assert set(skill_registry.list_skills()) == {
        "procedures",
        "experience",
        "knowledge",
        "tasks",
        "rules",
        "files",
        "system",
        "coding",
        "memory",
        "desktop",
        "desktop_uia",
        "vision",
        "web_search",
        "addons",
        "self_maintain",
        "commitments",
        "self_dev",
        "blender",
        "projects",
    }
    names = [t["function"]["name"] for t in skill_registry.get_all_tools()]
    assert names and len(names) == len(set(names))


def test_stream(fake_llama):
    fake_llama.script.append("<think>test</think>Hello")
    r = httpx.post(fake_llama.url + "/v1/chat/completions", json={"stream": True})
    assert "<think>" in r.text and r.text.endswith("data: [DONE]\n\n")
