"""Lock-screen exposure and voice handoff contracts."""
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2] / "mobile/android/app/src/main"
SRC = ROOT / "java/local/lena/mobile"
A = "{http://schemas.android.com/apk/res/android}"


def test_lock_screen_is_separate_and_private():
    activities = ET.parse(ROOT / "AndroidManifest.xml").findall("application/activity")
    exposed = [a for a in activities if a.get(A+"showWhenLocked") == "true"]
    assert len(exposed) == 1
    screen = exposed[0]
    assert screen.get(A+"name") == ".LockedVoiceActivity"
    assert screen.get(A+"exported") == "false"
    assert screen.get(A+"excludeFromRecents") == "true"
    assert screen.get(A+"turnScreenOn") == "true"


def test_locked_capture_requires_unlock_and_expires():
    code = (SRC / "LockedVoiceActivity.kt").read_text("utf8")
    assert "VolumeLenaService.consume(this,intent)" in code
    assert "FLAG_SECURE" in code
    assert "requestDismissKeyguard" in code
    assert "override fun onDismissCancelled(){discard()}" in code
    assert "guard.isDeviceLocked || guard.isKeyguardLocked" in code
    assert "SystemClock.elapsedRealtime()<expires" in code
    assert "frames.clear()" in code
    assert "client.send" not in code and "Companion(" not in code
    assert "putExtra(PendingVoice.EXTRA,token)" in code


def test_phone_rechecks_lock_and_permission_before_sending():
    code = (SRC / "MainActivity.kt").read_text("utf8")
    fn = code.split("private fun sendRecorded")[1].split("override fun onNewIntent")[0]
    before = fn.split("client.send")[0]
    for check in ("PendingVoice.take(token)", "guard.isDeviceLocked", "guard.isKeyguardLocked",
                  '"voice" !in grants', "!active", "newTurn()"):
        assert check in before
