"""Single local brain (MiMo text-only) for desktop mode.

The second brain and selectable brain table were removed; supervise now owns
exactly one GGUF and passes --mmproj only when a projector is configured.
"""
import os
from importlib.util import module_from_spec, spec_from_file_location

import pytest

spec = spec_from_file_location("supervise_p39", os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "supervise.py"))
supervise = module_from_spec(spec)
spec.loader.exec_module(supervise)


def test_mimo_brain_is_only_choice():
    assert supervise.BRAIN["model"] == "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf"
    assert not hasattr(supervise, "BRAINS")
    assert not hasattr(supervise, "resolve_brain")
    assert not hasattr(supervise, "start_with_fallback")


def test_text_only_command_has_no_projector(tmp_path, monkeypatch):
    monkeypatch.delenv("LENA_MMPROJ", raising=False)
    monkeypatch.setenv("LENA_MODELS", str(tmp_path))
    command = supervise.desktop_command()
    assert command[2] == str(tmp_path / "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf")
    assert "--mmproj" not in command
    assert "--n-cpu-moe" not in command


def test_optional_projector_is_passed(tmp_path, monkeypatch):
    monkeypatch.setenv("LENA_MODELS", str(tmp_path))
    monkeypatch.setenv("LENA_MMPROJ", "mmproj-custom.gguf")
    command = supervise.desktop_command()
    assert command[3] == "--mmproj"
    assert command[4] == str(tmp_path / "mmproj-custom.gguf")


def test_missing_model_raises_without_projector(tmp_path, monkeypatch):
    monkeypatch.delenv("LENA_MMPROJ", raising=False)
    monkeypatch.setenv("LENA_MODELS", str(tmp_path))
    monkeypatch.setattr(supervise, "log", lambda message: None)
    with pytest.raises(FileNotFoundError):
        supervise.start_desktop_server(tmp_path / "stop")


def test_missing_projector_still_checked_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("LENA_MODELS", str(tmp_path))
    monkeypatch.setenv("LENA_MMPROJ", "missing-mmproj.gguf")
    monkeypatch.setattr(supervise, "log", lambda message: None)
    (tmp_path / "MiMo-V2.6-Distill-Qwen-9B-Q6_K.gguf").touch()
    with pytest.raises(FileNotFoundError):
        supervise.start_desktop_server(tmp_path / "stop")
