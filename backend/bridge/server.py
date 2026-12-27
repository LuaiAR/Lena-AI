"""
WebSocket bridge between Python brain and Tauri frontend.
Sends character state + messages to the 3D interface and receives UI commands.
"""

import asyncio
import json
import secrets
from urllib.parse import parse_qs, urlsplit
from core.config import settings
from typing import Set, Optional, Callable, Awaitable
from loguru import logger

try:
    import websockets
    from websockets.server import WebSocketServerProtocol
    WEBSOCKETS_AVAILABLE = True
except ImportError:
    WEBSOCKETS_AVAILABLE = False
    logger.warning("websockets package not installed. Run: pip install websockets")


class BridgeServer:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765):
        self.host = host
        self.port = port
        self.clients: Set[WebSocketServerProtocol] = set()
        self._server = None
        self.token = None
        self.current_state = "idle"
        self.last_message = ""
        self.mic_enabled = False
        self.activity = None
        self.on_message: Optional[Callable[[dict], Awaitable[None]]] = None

    async def _handler(self, websocket: WebSocketServerProtocol):
        if self.token is not None:
            query = urlsplit(websocket.request.path).query
            values = parse_qs(query).get("token", [])
            if len(values) != 1 or not secrets.compare_digest(values[0].encode(), self.token.encode()):
                await websocket.close(code=1008, reason="Bridge token required")
                return
        from skills.approval import broker
        jobs = set()

        async def dispatch(payload):
            try:
                kind = payload.get("type")
                if kind == "approval.response":
                    broker.respond(payload.get("id"), payload.get("decision"))
                elif kind == "history_request":
                    from core.turns_db import history
                    limit = payload.get("limit", 50)
                    before = payload.get("before_id")
                    if type(limit) is not int or not 1 <= limit <= 100 or (
                        before is not None and (type(before) is not int or not 0 < before < 2**63)
                    ):
                        await self._send(websocket, {"type": "history", "error": "Invalid page"})
                        return
                    rows = await asyncio.to_thread(history, limit + 1, before)
                    await self._send(websocket, {"type": "history", "before_id": before,
                                                 "turns": rows[:limit], "has_more": len(rows) > limit})
                elif self.on_message:
                    await self.on_message(payload)
            except Exception:
                logger.exception("Bridge command failed")
                if payload.get("type") == "history_request":
                    await self._send(websocket, {"type": "history", "error": "History unavailable"})

        self.clients.add(websocket)
        logger.info(f"Frontend connected ({len(self.clients)} clients)")

        # Send current character state & mic state immediately on connect
        await self._send(websocket, {
            "type": "state",
            "state": self.current_state,
            "message": self.last_message,
        })
        await self._send(websocket, {
            "type": "mic_state",
            "enabled": self.mic_enabled,
        })
        if self.activity:
            await self._send(websocket, self.activity)

        try:
            async for message in websocket:
                try:
                    data = json.loads(message)
                    if not isinstance(data, dict):
                        continue
                    job = asyncio.create_task(dispatch(data))
                    jobs.add(job)
                    job.add_done_callback(jobs.discard)
                except json.JSONDecodeError:
                    pass
                except Exception as e:
                    logger.error(f"Error handling frontend message: {e}")
        except Exception:
            logger.exception("Bridge receive failed")
        finally:
            self.clients.discard(websocket)
            logger.info(f"Frontend disconnected ({len(self.clients)} clients)")

    async def _send(self, websocket, data: dict):
        try:
            await websocket.send(json.dumps(data, ensure_ascii=False))
        except Exception as e:
            logger.warning(f"Failed to send to client: {e}")

    async def broadcast(self, data: dict):
        if data.get("type") == "turn.started":
            self.activity = dict(data, steps=[])
        elif data.get("type") == "activity.step" and self.activity and self.activity["id"] == data.get("id"):
            step = data["step"]
            rows = self.activity["steps"]
            if step["seq"] == len(rows)+1:
                rows.append(step)
            elif 0 < step["seq"] <= len(rows):
                rows[step["seq"]-1] = step
        elif data.get("type") == "turn.control" and self.activity and self.activity["id"] == data.get("id"):
            self.activity["paused"] = data.get("action") == "pause"
            if data.get("action") == "quiet":
                self.activity["quiet"] = True
        elif data.get("type") == "trace" and self.activity and self.activity["id"] == data["payload"]["id"]:
            self.activity = None
        if data.get("type") == "mic_state":
            self.mic_enabled = bool(data.get("enabled", False))

        if not self.clients:
            return
        dead = set()
        for client in tuple(self.clients):
            try:
                await client.send(json.dumps(data, ensure_ascii=False))
            except Exception:
                dead.add(client)
        self.clients -= dead

    async def set_state(self, state: str, message: str = "", *, turn_id=None):
        from resources.monitor import monitor
        self.current_state = state
        monitor.changed()
        if message:
            self.last_message = message
        await self.broadcast({
            "type": "state",
            "state": state,
            **({"id": turn_id} if turn_id else {}),
            "message": message or self.last_message,
        })

    async def start(self):
        if not WEBSOCKETS_AVAILABLE:
            logger.error("Cannot start bridge: websockets not installed")
            return

        self.token = secrets.token_urlsafe(24) if settings.BRIDGE_REQUIRE_TOKEN else None
        self._server = await websockets.serve(
            self._handler, self.host, self.port,
            origins=["http://localhost:1420", "http://127.0.0.1:1420",
                     "http://tauri.localhost", "https://tauri.localhost", "tauri://localhost"],
        )
        if self.token:
            try:
                await asyncio.to_thread((settings.DATA_DIR / "bridge_token").write_text,
                                        self.token, encoding="utf-8")
            except OSError:
                await self.stop()
                raise
        logger.info(f"Bridge server running on ws://{self.host}:{self.port}")

    async def stop(self):
        if self._server:
            self._server.close()
            await self._server.wait_closed()


# Global instance
bridge = BridgeServer()
