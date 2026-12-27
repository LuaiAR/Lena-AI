"""Minimal JSON-RPC stdio fixture, no network or external service."""
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    if request["method"] == "initialize":
        result = dict(protocolVersion=request["params"]["protocolVersion"], capabilities={"tools": {}},
                      serverInfo=dict(name="fake", version="1"))
    elif request["method"] == "tools/list":
        result = {"tools": [dict(name=n, description="x"*200, inputSchema=dict(
            type="object", properties={"value":{"type":"string"}}, required=["value"]))
            for n in ("echo", "send_text")]}
    else:
        result = {"content":[{"type":"text","text":request["params"]["arguments"]["value"]}]}
    print(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=result)), flush=True)
