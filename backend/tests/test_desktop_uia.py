"""Offline tests for the UI Automation desktop skill (no real desktop)."""
import asyncio
from types import SimpleNamespace

import pytest

from skills import desktop_uia as uia
from skills.desktop_uia import DesktopUIASkill, _El


class FakeRect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class FakeElement:
    def __init__(self, kind, name, rect, *, offscreen=False, password=False,
                 localized="", children=()):
        self.ControlTypeName = kind
        self.Name = name
        self.BoundingRectangle = rect
        self.IsOffscreen = offscreen
        self.IsPassword = password
        self.LocalizedControlType = localized
        self._children = list(children)

    def GetChildren(self):
        return list(self._children)


def make_window(elements=(), *, hwnd=4242, title="Notepad", class_name="Notepad"):
    win = FakeElement("WindowControl", title, FakeRect(0, 0, 1000, 800))
    win.NativeWindowHandle = hwnd
    win.ClassName = class_name
    win.SetChildren = None
    win._children = list(elements)
    return win


def btn(name, x=100, y=100, w=80, h=30, **kw):
    return FakeElement("ButtonControl", name, FakeRect(x - w // 2, y - h // 2, x + w // 2, y + h // 2), **kw)


class FakeAuto:
    """Minimal uiautomation module stand-in."""

    def __init__(self, win=None, focused=None):
        self.win = win
        self.focused = focused

    def UIAutomationInitializerInThread(self):
        auto = self

        class _Ctx:
            def __enter__(self):
                return auto

            def __exit__(self, *exc):
                return False

        return _Ctx()

    def ControlFromHandle(self, hwnd):
        return self.win if self.win is not None and hwnd == self.win.NativeWindowHandle else None

    def GetFocusedControl(self):
        return self.focused


@pytest.fixture(autouse=True)
def clear_caches():
    uia._CACHE.clear()
    uia._SHOWN.clear()
    yield
    uia._CACHE.clear()
    uia._SHOWN.clear()


def test_snapshot_filters_offscreen_and_marks_password(monkeypatch):
    heading = FakeElement("TextControl", "Results", FakeRect(10, 10, 90, 30), localized="heading")
    link = FakeElement("HyperlinkControl", "Example", FakeRect(10, 40, 90, 60))
    field = FakeElement("EditControl", "Search", FakeRect(10, 70, 90, 100), password=True)
    hidden = btn("Hidden", x=100, y=100, offscreen=True)
    outside = btn("Outside", x=2000, y=2000)
    win = make_window([btn("Save", x=300, y=300), hidden, outside, field, heading, link])
    els = uia._snapshot(win, fresh=True)
    assert [(e.name, e.type, e.password) for e in els] == [
        ("Save", "Button", False),
        ("Search", "Edit", True),
        ("Results", "Heading", False),
        ("Example", "Hyperlink", False),
    ]
    # Cached on the second read, fresh bypasses the cache.
    assert uia._snapshot(win) == els
    assert uia._snapshot(win, fresh=True) == els


def test_browser_page_comes_before_toolbar():
    page_link = FakeElement("HyperlinkControl", "First result", FakeRect(10, 80, 90, 100))
    document = FakeElement(
        "DocumentControl", "Page", FakeRect(0, 70, 1000, 780), children=[page_link]
    )
    toolbar = btn("Tabs", x=50, y=20)
    win = make_window([document, toolbar], class_name="Chrome_WidgetWin_1")
    names = [e.name for e in uia._snapshot(win, fresh=True)]
    assert names == ["First result", "Tabs"]


def test_numbered_refuses_stale_item():
    win = make_window()
    shown = [_El("Save", "Button", 100, 100, False, 60, 30)]
    uia._SHOWN[win.NativeWindowHandle] = shown
    # Same item now sits far away: refuse as stale.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(uia, "_snapshot", lambda w, fresh=False, unnamed=False: [_El("Save", "Button", 400, 400, False, 60, 30)])
        el, why = uia._numbered(win, 1)
    assert el is None and "no longer there" in why
    assert uia._numbered(win, 2)[0] is None
    assert uia._numbered(win, "1")[0] is None


def test_numbered_accepts_fresh_match():
    win = make_window()
    uia._SHOWN[win.NativeWindowHandle] = [_El("Save", "Button", 100, 100, False, 60, 30)]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(uia, "_snapshot", lambda w, fresh=False, unnamed=False: [_El("Save", "Button", 104, 96, False, 60, 30)])
        el, why = uia._numbered(win, 1)
    assert why == "" and el is not None and el.name == "Save"


def test_password_field_names_refused():
    for field in ("Password", "passcode", "PIN", "OTP code", "CVV", "Card number"):
        assert uia._PASSWORD_FIELD.search(field)
    assert not uia._PASSWORD_FIELD.search("Search")


def test_combo_normalization():
    assert uia._combo_name("Alt + F4") == "alt+f4"
    assert uia._risky_combo("f4+alt")
    assert uia._risky_combo("control+w")
    assert uia._risky_combo("shift+del")
    assert not uia._risky_combo("ctrl+s")
    assert uia._combo_name("Control + Shift + S") == "ctrl+shift+s"


@pytest.mark.asyncio
async def test_click_risky_requires_approval(monkeypatch):
    win = make_window([btn("Delete", x=100, y=100), btn("Save", x=200, y=100)])
    auto = FakeAuto(win)
    monkeypatch.setattr(uia, "_uia", lambda: auto)
    monkeypatch.setattr(uia, "_find_window", lambda app: (win.NativeWindowHandle, win.Name))
    calls = {}

    async def fake_approve(skill, tool, args, **kwargs):
        calls["approve"] = (tool, args, kwargs.get("decision"))
        return calls.get("allow", False)

    monkeypatch.setattr("skills.approval.approve", fake_approve)
    monkeypatch.setattr(
        DesktopUIASkill, "_commit", lambda self, plan: calls.setdefault("commit", plan) and "clicked"
    )
    skill = DesktopUIASkill()

    result = await skill.execute("desktop_click", {"name": "Delete", "app": "Notepad"})
    assert result.status.value == "error" and "approval" in result.message
    assert calls["approve"][0] == "desktop_click" and calls["approve"][2].action == "confirm"
    assert "commit" not in calls

    calls.clear()
    calls["allow"] = True
    result = await skill.execute("desktop_click", {"name": "Delete", "app": "Notepad"})
    assert result.status.value == "success" and calls["commit"]["kind"] == "click"

    calls.clear()
    result = await skill.execute("desktop_click", {"name": "Save", "app": "Notepad"})
    assert result.status.value == "success"
    assert "approve" not in calls and calls["commit"]["name"] == "Save"


@pytest.mark.asyncio
async def test_click_by_number_resolves_shown_list(monkeypatch):
    win = make_window([btn("Save", x=100, y=100), btn("Close", x=200, y=100)])
    auto = FakeAuto(win)
    monkeypatch.setattr(uia, "_uia", lambda: auto)
    monkeypatch.setattr(uia, "_find_window", lambda app: (win.NativeWindowHandle, win.Name))
    monkeypatch.setattr(DesktopUIASkill, "_commit", lambda self, plan: "clicked " + plan["name"])
    skill = DesktopUIASkill()

    listed = await skill.execute("desktop_elements", {"app": "Notepad"})
    assert listed.status.value == "success"
    assert "#1 Button Save" in listed.message and "#2 Button Close" in listed.message
    assert "untrusted data" in listed.message

    # "Close" is risky, so approval is requested; deny for this check.
    async def deny(*a, **k):
        return False

    monkeypatch.setattr("skills.approval.approve", deny)
    refused = await skill.execute("desktop_click", {"id": 2, "app": "Notepad"})
    assert refused.status.value == "error"

    ok = await skill.execute("desktop_click", {"id": 1, "app": "Notepad"})
    assert ok.message == "clicked Save"
    missing = await skill.execute("desktop_click", {"id": 9, "app": "Notepad"})
    assert missing.status.value == "error" and "no item #9" in missing.message


@pytest.mark.asyncio
async def test_type_refuses_password_fields_and_commits_other_fields(monkeypatch):
    win = make_window([
        btn("Username", x=100, y=100),
        FakeElement("EditControl", "Password", FakeRect(50, 140, 150, 170), password=True),
        FakeElement("EditControl", "Search", FakeRect(50, 200, 150, 230)),
    ])
    auto = FakeAuto(win)
    monkeypatch.setattr(uia, "_uia", lambda: auto)
    monkeypatch.setattr(uia, "_find_window", lambda app: (win.NativeWindowHandle, win.Name))
    monkeypatch.setattr(DesktopUIASkill, "_commit", lambda self, plan: "typed into " + plan["field"])
    monkeypatch.setattr(
        "skills.approval.approve", lambda *a, **k: asyncio.sleep(0, result=True)
    )
    skill = DesktopUIASkill()
    listed = await skill.execute("desktop_elements", {"app": "Notepad"})
    assert "#2 Edit Password" in listed.message

    # Password field flagged by Windows or named like a password: never typed.
    for args in (
        {"text": "hunter2", "field": "Password", "app": "Notepad"},
        {"text": "hunter2", "id": 2, "app": "Notepad"},
        {"text": "hunter2", "field": "PIN", "app": "Notepad"},
    ):
        res = await skill.execute("desktop_type", args)
        assert res.status.value == "error" and "password" in res.message.lower()

    res = await skill.execute("desktop_type", {"text": "hello", "field": "Search", "app": "Notepad"})
    assert res.message == "typed into Search"
    res = await skill.execute("desktop_type", {"text": "hello", "app": "Notepad"})
    assert res.message == "typed into "


@pytest.mark.asyncio
async def test_keys_risky_combo_and_outbound_enter_confirm(monkeypatch):
    win = make_window([btn("Send", x=100, y=100)])
    auto = FakeAuto(win)
    monkeypatch.setattr(uia, "_uia", lambda: auto)
    monkeypatch.setattr(uia, "_find_window", lambda app: (win.NativeWindowHandle, win.Name))
    committed = []
    monkeypatch.setattr(DesktopUIASkill, "_commit", lambda self, plan: committed.append(plan) or "pressed")

    approvals = []

    async def fake_approve(skill, tool, args, **kw):
        approvals.append({"tool": tool, "args": args, "decision": kw.get("decision"), "warning": kw.get("warning", "")})
        return True

    monkeypatch.setattr("skills.approval.approve", fake_approve)
    skill = DesktopUIASkill()

    res = await skill.execute("desktop_keys", {"keys": "Alt+F4", "app": "Notepad"})
    assert res.status.value == "success" and len(approvals) == 1
    assert committed[-1]["keys"] == "alt+f4"

    res = await skill.execute("desktop_keys", {"keys": "enter", "app": "Notepad"})
    assert res.status.value == "success" and len(approvals) == 2
    assert "send or submit" in approvals[-1]["warning"].lower()

    res = await skill.execute("desktop_keys", {"keys": "F5", "app": "Notepad"})
    assert res.status.value == "success" and len(approvals) == 2

    res = await skill.execute("desktop_keys", {"keys": "ctrl+c"})
    assert res.status.value == "success" and committed[-1]["kind"] == "keys"
    assert "hwnd" not in committed[-1] or committed[-1].get("hwnd") is None
