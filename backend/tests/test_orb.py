from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "mobile/android/app/src/main/java/local/lena/mobile"


def test_orb_talk_and_lock_contract():
    talk = (SRC / "Assistant.kt").read_text("utf8")
    lock = (SRC / "LockedVoiceActivity.kt").read_text("utf8")
    design = (SRC / "Design.kt").read_text("utf8")
    orb = design.split("fun LenaOrb(")[1].split("fun LenaGlyph(")[0]
    assert "LenaOrb(" in talk and "onClick = onOrb" in talk
    assert "LenaOrb(" in lock and "level=power" in lock
    assert "contentDescription = description" in orb
    assert "if (onClick == null) modifier" in orb
    assert "level.coerceIn(0f, 1f)" in orb
    assert "remember(colors)" in orb
    assert "busy && !talking" in orb
    assert "infiniteRepeatable" in orb
