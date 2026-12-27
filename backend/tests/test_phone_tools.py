"""Android privacy and packaging contracts, runnable without an attached phone."""

from pathlib import Path
from xml.etree import ElementTree as ET

MAIN = Path(__file__).resolve().parents[2] / "mobile/android/app/src/main"
ANDROID = "{http://schemas.android.com/apk/res/android}"


def test_phone_permissions_are_scoped():
    manifest = ET.parse(MAIN / "AndroidManifest.xml")
    permissions = {
        node.get(ANDROID + "name") for node in manifest.findall("uses-permission")
    }
    assert permissions == {"com.android.alarm.permission.SET_ALARM"} | {
        "android.permission." + name
        for name in (
            "CAMERA",
            "READ_CONTACTS",
            "CALL_PHONE",
            "READ_CALENDAR",
            "WRITE_CALENDAR",
            "BLUETOOTH_CONNECT",
            "BLUETOOTH",
            "ACCESS_COARSE_LOCATION",
            "ACCESS_FINE_LOCATION",
            "INTERNET",
            "RECORD_AUDIO",
            "POST_NOTIFICATIONS",
            "ACCESS_NETWORK_STATE",
        )
    }
    (provider,) = manifest.findall("application/provider")
    assert provider.get(ANDROID + "authorities") == "${applicationId}.studio"
    assert provider.get(ANDROID + "exported") == "false"
    assert provider.get(ANDROID + "grantUriPermissions") == "true"
    assert provider.find("meta-data").get(ANDROID + "resource") == "@xml/studio_paths"
    (entry,) = ET.parse(MAIN / "res/xml/studio_paths.xml").getroot()
    assert entry.tag == "cache-path" and entry.get("path") == "studio/"


def test_alert_job_requires_android_scheduler():
    services = ET.parse(MAIN / "AndroidManifest.xml").findall("application/service")
    (service,) = [
        node for node in services if node.get(ANDROID + "name") == ".TaskAlerts"
    ]
    assert service.get(ANDROID + "permission") == "android.permission.BIND_JOB_SERVICE"


def test_arguments_must_be_grounded_in_the_current_utterance():
    from mobile.phone_actions import checked

    def choose(kind, text, query=""):
        return checked({"intent": kind, "query": query}, text, False)

    assert choose("alarm", "Wake me at 7:15 p.m.") == {
        "kind": "alarm",
        "hour": 19,
        "minute": 15,
    }
    assert choose("alarm", "At seven AM please")["hour"] == 7
    for ambiguous in ("7", "24:00", "7am or 8am"):
        assert choose("alarm", ambiguous)["kind"] == "needTime"
    assert choose("timer", "A countdown of three minutes")["seconds"] == 180
    assert choose("timer", "1.5 hours")["kind"] == "needDuration"
    assert choose("agenda", "Am I free tomorrow?")["day"] == "tomorrow"
    assert choose(
        "event", "Block tomorrow at 1 pm for Lunch for 30 minutes", "Lunch"
    ) == {
        "kind": "event",
        "title": "Lunch",
        "day": "tomorrow",
        "hour": 13,
        "minute": 0,
        "minutes": 30,
    }
    assert choose("event", "Lunch at noon", "Lunch")["kind"] == "needDay"
    assert choose("call", "Can you ring Alex?", "Alex") == {
        "kind": "call",
        "query": "Alex",
    }
    assert (
        choose("dial", "Dial +1 (202) 555-0100", "+1 (202) 555-0100")["query"]
        == "+12025550100"
    )
    assert choose("lookup", "Sam's number please", "Sam")["query"] == "Sam"
    assert choose("call", "Call Alex", "Bob") is None
    assert choose("sms", "Text someone", "Invented message") is None
    assert choose("photo", "Never open the camera") is None
    assert choose("call", "Call *123#", "123") is None
    assert choose("call", "Call Alex and then Bob", "Alex") is None
    assert choose("call", "Dial tel:12345", "tel:12345") is None
    assert choose("mapSearch", "A coffee shop", "some other shop") is None
    assert choose("chat", "I used to work in a cafe") is None


def test_phone_action_routing(tmp_path, monkeypatch):
    import asyncio
    import uuid
    from unittest.mock import AsyncMock, Mock

    from mobile.gateway import History
    from mobile.routes import Routes

    monkeypatch.setattr(
        "mobile.decision.decide", AsyncMock(return_value={"kind": "photo"})
    )
    for voice in (True, False):
        server = Routes(tmp_path, tmp_path, "")
        server.decode = Mock(return_value="Take a photo.")
        server.say = AsyncMock()
        server.warm_models = Mock()
        send = AsyncMock()
        ticket = str(uuid.uuid4())
        body = {
            "start": True,
            "end": True,
            "pcm": "AAA=",
            "phoneAction": ticket,
            "text": "Take a photo.",
        }
        history = History()
        history.sync = True
        asyncio.run(server("test", "voice" if voice else "chat", body, history, send))
        server.say.assert_not_awaited()
        assert send.await_args_list[-2].args == (
            {"phoneAction": ticket, "command": {"kind": "photo"}},
        )
        assert send.await_args_list[-1].args == ({"done": True},)
        assert not history and not list(tmp_path.iterdir())


def test_all_direct_actions_have_android_handlers():
    from mobile.phone_actions import TOOLS

    source = MAIN / "java/local/lena/mobile"
    desk = (source / "MainActivity.kt").read_text(encoding="utf-8")
    handset = (source / "Handset.kt").read_text(encoding="utf-8")
    for kind in set(TOOLS) - {"chat", "clarify", "decline"}:
        assert f'"{kind}"' in handset + desk
    assert "showTools" not in desk and "offerTools" not in desk
    assert 'o.optString("phoneAction")==ticketForAction' in desk
    assert "ticketForAction.isNotEmpty()" in desk
    assert "Lifecycle.State.RESUMED" in desk


def test_volume_shortcut_is_opt_in_accessibility_service():
    manifest = ET.parse(MAIN / "AndroidManifest.xml")
    services = {
        node.get(ANDROID + "name"): node
        for node in manifest.findall("application/service")
    }
    service = services[".VolumeLenaService"]
    assert service.get(ANDROID + "permission") == (
        "android.permission.BIND_ACCESSIBILITY_SERVICE"
    )
    assert service.get(ANDROID + "exported") == "true"
    meta = service.find("meta-data")
    assert meta.get(ANDROID + "name") == "android.accessibilityservice"
    assert meta.get(ANDROID + "resource") == "@xml/lena_keys"
    config = ET.parse(MAIN / "res/xml/lena_keys.xml").getroot()
    assert config.get(ANDROID + "canRequestFilterKeyEvents") == "true"
    assert config.get(ANDROID + "accessibilityFlags") == "flagRequestFilterKeyEvents"
    assert config.get(ANDROID + "accessibilityEventTypes") == "typeWindowStateChanged"
    assert config.get(ANDROID + "settingsActivity") == "local.lena.mobile.MainActivity"
    assert config.get(ANDROID + "canRetrieveWindowContent") != "true"
    activity = next(
        node
        for node in manifest.findall("application/activity")
        if node.get(ANDROID + "name") == ".MainActivity"
    )
    assert activity.get(ANDROID + "launchMode") == "singleTop"
    service_source = (MAIN / "java/local/lena/mobile/VolumeLenaService.kt").read_text(
        encoding="utf-8"
    )
    assert "KEYCODE_VOLUME_DOWN" in service_source
    assert "KEYCODE_VOLUME_UP" not in service_source
    assert "event.text" not in service_source
    assert "FLAG_REQUEST_FILTER_KEY_EVENTS" in service_source
    assert "Intent.FLAG_ACTIVITY_NEW_TASK" in service_source
    main = (MAIN / "java/local/lena/mobile/MainActivity.kt").read_text(
        encoding="utf-8"
    )
    assert "override fun onNewIntent" in main
    assert "VolumeLenaService.isEnabled" in main
    assert "Settings.ACTION_ACCESSIBILITY_SETTINGS" in main
    assert "listen(true,false)" in main


def test_location_dialog_uses_compose_lifecycle():
    source = MAIN / "java/local/lena/mobile"
    location = (source / "LocationPanel.kt").read_text(encoding="utf-8")
    assert "LocalLifecycleOwner.current.lifecycle" in location
    assert "context as androidx.lifecycle.LifecycleOwner" not in location
    assert "Lifecycle.Event.ON_STOP" in location
    assert "LocationPanel(true)" in (source / "Handset.kt").read_text(encoding="utf-8")
