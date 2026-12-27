"""Private Neural Core API. Only the native brain window owns the stdio pipes."""

import json
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    channel = sys.stdout
    sys.stdout = sys.stderr

from agent import missions
from mobile.gateway import ALLOWED, atomic_write
from mobile.phone_access import devices



def phones(body):
    root = Path(os.environ["LOCALAPPDATA"]) / "LenaMobile"
    pairs = dict(devices(root, include_paused=True))
    if body["action"] == "permissions":
        device = body["device"]
        current = pairs.get(device)
        if current is None or sorted(current) != body.get("previous"):
            raise ValueError("Phone access changed. Refresh and verify the device ID.")
        selected = body.get("scopes")
        if (
            not isinstance(selected, list)
            or not all(
                isinstance(scope, str) and scope in ALLOWED for scope in selected
            )
            or len(selected) != len(set(selected))
        ):
            raise ValueError("Invalid phone permissions.")
        payload = sorted(selected) if selected else {"paused": True}
        atomic_write(root / (device + ".json"), json.dumps(payload).encode())
        pairs = dict(devices(root, include_paused=True))
    elif body["action"] != "list":
        raise ValueError("Unknown phone command")
    last = {}
    log = root / "audit.jsonl"
    if log.is_file():
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 1024 * 1024))
            for line in stream:
                try:
                    stamp, device, event = json.loads(line)
                    if event == "connected" and device in pairs and type(stamp) is int:
                        last[device] = stamp
                except (TypeError, ValueError):
                    continue
    result = [
        dict(id=k, scopes=sorted(v), connected=last.get(k, 0)) for k, v in pairs.items()
    ]
    result.sort(key=lambda row: row["connected"], reverse=True)
    return dict(devices=result, available=sorted(ALLOWED))


def goals(body):
    action = body["action"]
    if action == "create":
        missions.create(
            body["goal"],
            int(body["interval"]),
            int(body["runs"]),
            body["query"],
            body["tasks"],
        )
    elif action in ("feedback", "pause", "resume"):
        missions.update(body["id"], action, body.get("feedback", ""))
    elif action in ("paused", "ambient") and type(body.get("on")) is bool:
        missions.flag(action, body["on"])
    elif action != "list":
        raise ValueError("Unknown owner command")
    return dict(
        paused=missions.paused(),
        ambient=(missions.folder() / "ambient").is_file(),
        goals=[
            dict(**row, id=key, reliability=missions.reliability(row))
            for key, row in missions.load().items()
        ],
    )


def assistant(body):
    from agent import post_reviews
    if body.get("action") != "open":
        return post_reviews.request(body)
    import webbrowser
    result = post_reviews.request({"action": "list"})
    for row in result["items"]:
        if (row["id"] == body.get("id") and row["rev"] == body.get("rev")
                and row["state"] == "released" and not result["paused"]):
            if not webbrowser.open(post_reviews.SITES[row["platform"]]):
                raise ValueError("Open the official website manually.")
            result["result"] = "Opened website. Check your account before sharing."
            return result
    raise ValueError("Refresh and approve this version first.")


def handle(req):
    if not isinstance(req, dict) or req.get("page") not in ("owner", "phone", "assistant"):
        raise ValueError("Unknown workspace")
    return {"phone": phones, "owner": goals, "assistant": assistant}[req["page"]](req["body"])


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            payload = {"ok": handle(json.loads(line))}
            response = json.dumps(payload, allow_nan=False)
        except ValueError as exc:
            response = json.dumps({"error": str(exc)[:260]})
        except Exception:
            response = json.dumps(
                {"error": "Request failed. Check settings and refresh before retrying."}
            )
        print(response, file=channel, flush=True)
