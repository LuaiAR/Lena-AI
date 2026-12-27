"""Run from backend with python -m mobile PRIVATE_IPV4."""

import argparse
import asyncio
import os
from pathlib import Path

from .gateway import Gateway, listen, private, tls
from .routes import Routes


async def main(host, fast_voice=False):
    from core.config import build_system_prefix, settings

    root = Path(os.environ["LOCALAPPDATA"]) / "LenaMobile"
    from .jobs import recover

    print("Document recovery", await asyncio.to_thread(recover, root))
    ctx, pin = await asyncio.to_thread(tls, root, host)
    gateway = Gateway(
        root,
        Routes(
            root,
            settings.DATA_DIR,
            build_system_prefix("lena-brain", "http://127.0.0.1:8080/v1"),
            fast_voice=fast_voice,
        ),
    )
    async with await listen(gateway, host, 9443, ctx):
        print("Encrypted mobile gateway ready on", host)
        print("pair chat device | revoke DEVICE_ID | suspend | quit")
        while True:
            words = (await asyncio.to_thread(input, "> ")).split()
            if not words:
                continue
            if words == ["quit"]:
                break
            if words == ["suspend"]:
                await gateway.revoke()
                break
            try:
                if words[0] == "pair":
                    print(host + "|" + pin + "|" + gateway.invite(set(words[1:])))
                elif len(words) == 2 and words[0] == "revoke":
                    await gateway.revoke(words[1])
            except ValueError:
                print("Invalid command")
    await gateway.revoke()


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = "1"
    parser = argparse.ArgumentParser()
    parser.add_argument("host")
    parser.add_argument(
        "--fast-voice",
        action="store_true",
        help="Use cached Whisper base on CPU for this gateway only. Recognition may be less accurate.",
    )
    args = parser.parse_args()
    asyncio.run(main(private(args.host), args.fast_voice))
