import runpy
from pathlib import Path

check=runpy.run_path(str(Path(__file__).resolve().parents[2]/"scripts/check_public.py"))["check"]


def test_public_boundaries():
    for name in ("backend/.env","data/events.json","user.jks","voice.wav","Models/test.gguf","mobile/local.properties"):
        assert check(name,b"example")
    assert check("file.py",b"ghp_"+b"a"*36)
    assert check("mobile/android/gradle/wrapper/gradle-wrapper.jar",b"tampered")
    assert check("backend/.env.example",b"API_KEY=") is None
