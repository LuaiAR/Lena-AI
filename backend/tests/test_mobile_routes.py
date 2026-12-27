from unittest.mock import AsyncMock

import pytest
from mobile.exchange import desktop, exchange
from mobile.gateway import Gateway, History
from mobile.platforms import POLICIES, summary
from mobile.routes import Routes, read_panel, vault

DEVICE = "a" * 64


@pytest.mark.parametrize("platform", list(POLICIES))
def test_mobile_drafts(platform):
    profile = POLICIES[platform]
    assert platform in profile.prepare("Compose a test")
    assert not hasattr(profile, "send")
    with pytest.raises(ValueError):
        profile.prepare(" ")


@pytest.mark.asyncio
async def test_mobile_counts_only(capsys):
    send = AsyncMock()

    async def share(body):
        await Routes.__call__(None, DEVICE, "alerts", body, [], send)

    for data in [{"Message": 61}, {"Mail": True}, {"Call": -1}, {"private": 1}, {}]:
        with pytest.raises(ValueError):
            await share({"counts": data})
    with pytest.raises(ValueError):
        await share({"counts": {"Mail": 2}, "text": "private"})
    assert not capsys.readouterr().out
    await share({"counts": {"Mail": 2}})
    send.assert_awaited_once_with({"panel": {"shared_counts": {"Mail": 2}}})


@pytest.mark.asyncio
async def test_mobile_reply_length(tmp_path):
    from types import SimpleNamespace

    history = History()
    for action in ("save", "get", "forget"):
        await Routes.__call__(
            SimpleNamespace(folder=tmp_path),
            DEVICE,
            "memory",
            {"key": "preference", "value": "concise", "action": action},
            history,
            AsyncMock(),
        )
        assert history.preference.get("value") == (
            "concise" if action != "forget" else None
        )
    assert not getattr(History(), "preference", {})


def test_mobile_metrics():
    assert summary(
        [{"views": 10, "interactions": 3}, {"views": 11, "interactions": 1}]
    )["review"]
    with pytest.raises(ValueError):
        summary([{"views": 0, "interactions": 1}] * 2)


def test_mobile_documents(tmp_path):
    raw = {"text": "Example text Ω"}
    receipt = exchange(tmp_path, DEVICE, "upload", raw)
    assert (
        not receipt["duplicate"]
        and exchange(tmp_path, DEVICE, "upload", raw)["duplicate"]
    )
    ticket = receipt["ticket"]
    out = tmp_path / "review.txt"
    desktop(tmp_path, DEVICE, ticket, out)
    assert out.read_text(encoding="utf-8") == raw["text"]
    with pytest.raises(FileExistsError):
        desktop(tmp_path, DEVICE, ticket, out)
    with pytest.raises(ValueError):
        exchange(tmp_path, DEVICE, "receive", {"ticket": "../../secret"})
    with pytest.raises(FileNotFoundError):
        exchange(tmp_path, DEVICE, "receive", receipt)
    exchange(tmp_path, DEVICE, "export", raw)
    assert exchange(tmp_path, DEVICE, "receive", receipt)["text"] == raw["text"]
    with pytest.raises(FileNotFoundError):
        exchange(tmp_path, "b" * 64, "receive", receipt)
    with pytest.raises(ValueError):
        exchange(tmp_path, DEVICE, "upload", {"text": "x" * 24001})


@pytest.mark.asyncio
async def test_mobile_data(tmp_path):
    item = {"action": "save", "key": "preference", "value": "detailed"}
    assert vault(tmp_path, DEVICE, item)["preference"]["value"] == "detailed"
    path = tmp_path / (DEVICE + ".vault")
    assert b"detailed" not in path.read_bytes()
    with pytest.raises(ValueError):
        vault(tmp_path, DEVICE, item | {"key": "secret"})
    with pytest.raises(ValueError):
        vault(tmp_path, DEVICE, item | {"value": "123456"})
    assert vault(tmp_path, DEVICE, item | {"action": "forget"}) == {}
    await Gateway(tmp_path, AsyncMock()).revoke(DEVICE)
    assert not path.exists()


@pytest.mark.asyncio
async def test_mobile_bounded(tmp_path):
    server = Routes(tmp_path, tmp_path, "test")
    send = AsyncMock()
    for operation in [
        "trade",
        "approval.response",
        "withdraw",
        "shell",
        "publish",
        "quant.control",
    ]:
        with pytest.raises(ValueError):
            await server(DEVICE, operation, {}, History(), send)
    with pytest.raises(ValueError):
        await server(DEVICE, "voice", {"pcm": "AAAA"}, History(), send)
    assert not read_panel(tmp_path, "tasks")
    with pytest.raises(ValueError):
        read_panel(tmp_path, "quant_read")
    assert not list(tmp_path.iterdir())
    async with server.lock:
        await server(DEVICE, "chat", {"text": "hi"}, History(), send)
    assert "error" in send.await_args.args[0]


@pytest.mark.asyncio
async def test_mobile_device_and_model_status(tmp_path):
    server = Routes(tmp_path, tmp_path, "test")
    send = AsyncMock()
    await server(DEVICE, "device", {}, History(), send)
    panel = send.await_args.args[0]["panel"]
    assert set(panel) == {"cpu", "ram", "inference"}
    assert panel["inference"] == "local only"

    send.reset_mock()
    await server(DEVICE, "model_status", {}, History(), send)
    status = send.await_args.args[0]["panel"]["model_status"]
    assert status["model"]["file"].endswith(".gguf")
    assert status["model"]["status"] in ("Available", "Missing")
    assert "ram_available_gb" in status["system"]


def test_mobile_expired_invitation(tmp_path):
    g = Gateway(tmp_path, AsyncMock())
    token = g.invite({"chat"})
    g.pending = token, 0, ["chat"]
    with pytest.raises(ValueError):
        g.register(DEVICE, token)
    with pytest.raises(ValueError):
        g.invite({"admin"})


def test_mobile_job_retry(tmp_path):
    from mobile.jobs import analyze

    ticket = exchange(tmp_path, DEVICE, "upload", {"text": "hello world hello"})[
        "ticket"
    ]
    result = analyze(tmp_path, DEVICE, ticket)
    assert result["words"] == 3 and result["unique_words"] == 2
    assert analyze(tmp_path, DEVICE, ticket) == result
    with pytest.raises(FileNotFoundError):
        analyze(tmp_path, "b" * 64, ticket)
