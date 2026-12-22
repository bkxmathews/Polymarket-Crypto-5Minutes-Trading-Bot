"""One public WSS connection. Standalone, no application or database imports."""

import asyncio
import json
import os
import re
import socket
import ssl
import sys
import threading
import time


def watchdog(parent):
    # Even if the event loop or getaddrinfo hangs, don't outlive the worker.
    while True:
        time.sleep(0.5)
        if os.getppid() != parent:
            os._exit(71)


async def run(cfg):
    sys.path.append(cfg["packages"])
    from websockets.asyncio.client import connect

    url = cfg["url"]
    if cfg["ca"]:
        if not re.fullmatch(r"wss://127\.0\.0\.1:\d+/(spot|market)", url):
            raise ValueError("loopback only")
    elif (
        url != "wss://ws-subscriptions-clob.polymarket.com/ws/market"
        and not re.fullmatch(
            r"wss://stream\.binance\.com:443/stream\?streams=[a-zA-Z@/]+", url
        )
    ):
        raise ValueError("public markets only")
    tls = ssl.create_default_context(cafile=cfg["ca"])
    tls.verify_flags |= ssl.VERIFY_X509_STRICT
    rx, tx = await asyncio.open_connection(sock=socket.socket(fileno=0), limit=16384)
    seq = 0

    async def emit(kind, payload=""):
        nonlocal seq
        seq += 1
        frame = [
            cfg["generation"],
            cfg["origin"],
            seq,
            time.time(),
            time.monotonic(),
            kind,
            payload,
        ]
        tx.write(
            json.dumps(frame, ensure_ascii=False, separators=(",", ":")).encode()
            + b"\n"
        )
        await asyncio.wait_for(tx.drain(), 1)

    async def commands(ws):
        expected = 1
        while line := await rx.readline():
            generation, n, data = json.loads(line)
            if (
                generation != cfg["generation"]
                or n != expected
                or type(data) is not str
            ):
                raise ValueError("invalid command")
            expected += 1
            if data != "PING":
                sub = json.loads(data)
                if sub.get("operation", sub.get("type")) not in (
                    "market",
                    "subscribe",
                    "unsubscribe",
                ) or not all(
                    isinstance(x, str) and x.isdigit() for x in sub["assets_ids"]
                ):
                    raise ValueError("invalid subscription")
            await ws.send(data)

    async def beats():
        while True:
            await asyncio.sleep(1)
            await emit("beat")

    async def inbound(ws):
        while True:
            data = await ws.recv()
            if not isinstance(data, str):
                raise ValueError("text only")
            await emit("data", data)

    try:
        async with connect(
            url, proxy=None, ssl=tls, compression=None, **cfg["options"]
        ) as ws:
            await emit("ready")
            tasks = [
                asyncio.create_task(c) for c in (commands(ws), beats(), inbound(ws))
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as exc:
        reason = type(exc).__name__
        if (
            getattr(getattr(exc, "sent", None), "reason", None)
            == "keepalive ping timeout"
        ):
            reason = "keepalive_timeout"
        await emit("error", reason)
    finally:
        tx.close()
        await tx.wait_closed()


if __name__ == "__main__":
    config = json.loads(sys.argv[1])
    threading.Thread(target=watchdog, args=(config["parent"],), daemon=True).start()
    asyncio.run(run(config))
