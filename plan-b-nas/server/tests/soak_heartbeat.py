"""心跳 soak 与 RTT 统计（P0 验收：30 min 心跳 0 断流；RTT P50 ≤ 30 ms、P95 ≤ 100 ms）。

用法（在 plan-b-nas/server 下）：
  python tests/soak_heartbeat.py --token 0123456789abcdef --seconds 1800
  python tests/soak_heartbeat.py --token 0123456789abcdef --seconds 60 --interval 0.5   # 快速冒烟

行为：hello 握手后按 interval 发 ping{"ts":seq} 并等 pong；期间回应服务端 ping。
断连/超时：记录一次断流，按 1→2→4→8 s 退避重连并继续，直到时间到。
退出码：0 = 达标（断流 0、丢包 0、P50/P95 在阈值内）；1 = 未达标。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import protocol as P  # noqa: E402


def pct(sorted_vals, p: float) -> float:
    if not sorted_vals:
        return float("nan")
    k = min(len(sorted_vals) - 1, max(0, math.ceil(p * len(sorted_vals)) - 1))
    return sorted_vals[k]


async def run(args) -> int:
    loop = asyncio.get_running_loop()
    t_start = time.monotonic()
    t_end = t_start + args.seconds
    last_report = t_start
    rtts: list = []
    pings = lost = disconnects = 0

    reader = writer = rx_task = None
    pending: dict = {}
    hello_fut = None
    link_dead = [False]

    async def drop():
        nonlocal reader, writer, rx_task
        try:
            if writer is not None:
                writer.close()
        except Exception:  # noqa: BLE001
            pass
        if rx_task is not None:
            rx_task.cancel()
        reader = writer = rx_task = None

    async def connect() -> bool:
        nonlocal reader, writer, rx_task, pending, hello_fut, link_dead
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(args.host, args.port), timeout=5.0)
        except (OSError, asyncio.TimeoutError) as e:
            print(f"connect failed: {e}")
            return False
        pending = {}
        link_dead = [False]
        hello_fut = loop.create_future()

        async def rx():
            buf = P.FrameBuffer()
            try:
                while True:
                    chunk = await reader.read(65536)
                    if not chunk:
                        break
                    for ftype, payload in buf.feed(chunk):
                        if ftype != P.TYPE_JSON:
                            continue
                        m = json.loads(payload.decode("utf-8"))
                        t = m.get("t")
                        if t == "ping":
                            writer.write(P.encode_json({"t": "pong", "ts": m.get("ts")}))
                            await writer.drain()
                        elif t == "pong":
                            fut = pending.pop(m.get("ts"), None)
                            if fut is not None and not fut.done():
                                fut.set_result(time.monotonic())
                        elif t == "hello_ok":
                            if not hello_fut.done():
                                hello_fut.set_result(m)
                        elif t == "err":
                            if m.get("code") == "bad_state":
                                continue
                            if not hello_fut.done():
                                hello_fut.set_exception(ConnectionError(f"err {m.get('code')}: {m.get('msg')}"))
                            link_dead[0] = True
                            try:
                                writer.close()
                            except Exception:  # noqa: BLE001
                                pass
                            return
            except (ConnectionError, OSError):
                pass
            finally:
                link_dead[0] = True
                for fut in pending.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("link closed"))

        rx_task = asyncio.create_task(rx())
        writer.write(P.encode_json({"t": "hello", "proto": P.PROTO_VERSION, "device": args.sn,
                                    "token": args.token, "app": "soak"}))
        await writer.drain()
        try:
            ok = await asyncio.wait_for(hello_fut, timeout=4.0)
        except Exception as e:  # noqa: BLE001
            print(f"hello failed: {e}")
            await drop()
            return False
        print(f"hello_ok: {json.dumps(ok, ensure_ascii=False)}")
        return True

    connected = False
    outage_counted = True    # 初始未连接不算断流
    backoff = 1.0
    seq = 0
    while time.monotonic() < t_end:
        now = time.monotonic()
        if not connected:
            if not outage_counted:
                outage_counted = True
                print(f"disconnect #{disconnects} -> reconnect in {backoff:.0f}s")
                await asyncio.sleep(min(backoff, max(0.0, t_end - now)))
                backoff = min(backoff * 2, 8.0)
                continue
            if await connect():
                connected = True
                backoff = 1.0
            else:
                await asyncio.sleep(min(backoff, max(0.0, t_end - time.monotonic())))
                backoff = min(backoff * 2, 8.0)
            continue

        if link_dead[0] or rx_task is None or rx_task.done():
            await drop()
            connected = False
            if outage_counted:
                disconnects += 1
                outage_counted = False
                backoff = 1.0
            continue

        # 发一次 ping 并等对应 pong
        seq += 1
        t_send = time.monotonic()
        fut = loop.create_future()
        pending[seq] = fut
        pings += 1
        ok_pong = False
        try:
            writer.write(P.encode_json({"t": "ping", "ts": seq}))
            await writer.drain()
            t_recv = await asyncio.wait_for(fut, timeout=args.pong_timeout)
            rtts.append((t_recv - t_send) * 1000.0)
            ok_pong = True
        except asyncio.TimeoutError:
            lost += 1
            print(f"pong timeout (ts={seq})")
        except (ConnectionError, OSError):
            lost += 1
        pending.pop(seq, None)

        if not ok_pong or link_dead[0] or rx_task is None or rx_task.done():
            await drop()
            connected = False
            if outage_counted:
                disconnects += 1
                outage_counted = False
                backoff = 1.0
            continue

        now = time.monotonic()
        if args.report_every > 0 and now - last_report >= args.report_every:
            last_report = now
            sv = sorted(rtts)
            print(f"[{now - t_start:6.1f}s] pings={pings} rtt n={len(sv)} "
                  f"p50={pct(sv, 0.5):.1f}ms p95={pct(sv, 0.95):.1f}ms max={sv[-1]:.1f}ms "
                  f"lost={lost} disconnects={disconnects}")

        sleep = args.interval - (time.monotonic() - t_send)
        if sleep > 0:
            await asyncio.sleep(min(sleep, max(0.0, t_end - time.monotonic())))

    await drop()
    elapsed = time.monotonic() - t_start
    sv = sorted(rtts)
    p50 = pct(sv, 0.5) if sv else float("nan")
    p95 = pct(sv, 0.95) if sv else float("nan")
    print("=" * 60)
    print(f"duration={elapsed:.1f}s interval={args.interval}s pings={pings} pongs={len(sv)} lost={lost} disconnects={disconnects}")
    if sv:
        print(f"RTT ms: min={sv[0]:.2f} p50={p50:.2f} p95={p95:.2f} p99={pct(sv, 0.99):.2f} max={sv[-1]:.2f}")
    ok = (lost == 0 and disconnects == 0 and len(sv) > 0 and p50 <= args.max_p50 and p95 <= args.max_p95)
    print(f"RESULT: {'PASS' if ok else 'FAIL'} (要求: disconnects=0 lost=0 P50<={args.max_p50}ms P95<={args.max_p95}ms)")
    return 0 if ok else 1


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="方案 B 心跳 soak / RTT 统计")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--sn", default="SN-DEMO-0001")
    ap.add_argument("--token", default="0123456789abcdef")
    ap.add_argument("--seconds", type=float, default=1800.0)
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--pong-timeout", type=float, default=4.0)
    ap.add_argument("--report-every", type=float, default=10.0)
    ap.add_argument("--max-p50", type=float, default=30.0)
    ap.add_argument("--max-p95", type=float, default=100.0)
    return ap.parse_args(argv)


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(run(parse_args())))
    except KeyboardInterrupt:
        raise SystemExit(130)
