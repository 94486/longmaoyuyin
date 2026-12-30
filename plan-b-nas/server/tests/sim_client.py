"""模拟叮当端（协议 v1）自测客户端：无设备/无 App 时验证 NAS 服务端。

用法（在 plan-b-nas/server 下）：
  python tests/sim_client.py --token 0123456789abcdef                 # 默认发 0.6s 440Hz 测试音 + 0.4s 静音
  python tests/sim_client.py --token 0123456789abcdef --wav foo.wav   # 发真实录音（16k/mono/16bit wav）
  python tests/sim_client.py --token 0123456789abcdef --tone 0 --tail 0.6  # 纯静音 → nomatch no_speech
  python tests/sim_client.py --token 0123456789abcdef --repeat 3 --realtime  # 实时节奏连发 3 次

流程：hello → hello_ok → wake → 40 ms PCM 帧 →（等 final/nomatch）→ ack → end。
退出码：0=得到结论；1=超时无结论；2=参数/连接/握手错误。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import protocol as P  # noqa: E402


def load_pcm(args) -> bytes:
    if args.raw:
        with open(args.raw, "rb") as f:
            return f.read()
    pcm = b""
    if args.wav:
        with wave.open(args.wav, "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, 16000):
                raise SystemExit(
                    "wav 需为 16 kHz / 单声道 / 16-bit，实际为 "
                    f"{w.getframerate()} Hz / {w.getnchannels()} ch / {w.getsampwidth() * 8} bit"
                )
            pcm = w.readframes(w.getnframes())
    elif args.tone > 0:
        pcm += P.make_tone_pcm(int(args.tone * 1000), freq=args.freq, amp=args.amp)
    if args.tail > 0:
        pcm += P.make_silence_pcm(int(args.tail * 1000))
    return pcm


async def amain(args) -> int:
    pcm = load_pcm(args)
    frames = P.iter_pcm_frames(pcm, args.frame)
    print(f"PCM: {len(pcm)} B ({len(pcm) / 32:.0f} ms) -> {len(frames)} 帧 × {args.frame} B")
    t0 = time.monotonic()
    state = {"got": None, "hello": None, "eof": False}

    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(args.host, args.port), timeout=5.0)
    except (OSError, asyncio.TimeoutError) as e:
        print(f"连接失败 {args.host}:{args.port}: {e}")
        return 2

    async def rx():
        buf = P.FrameBuffer()
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    state["eof"] = True
                    print(f"[{time.monotonic() - t0:6.3f}s] <- EOF")
                    break
                for ftype, payload in buf.feed(chunk):
                    if ftype == P.TYPE_JSON:
                        m = json.loads(payload.decode("utf-8"))
                        t = m.get("t")
                        if t == "ping":
                            writer.write(P.encode_json({"t": "pong", "ts": m.get("ts")}))
                            await writer.drain()
                            continue
                        if t == "pong":
                            continue
                        print(f"[{time.monotonic() - t0:6.3f}s] <- {json.dumps(m, ensure_ascii=False)}")
                        if t == "partial" and m.get("ep"):
                            state["ep_t"] = time.monotonic()
                        if t in ("final", "nomatch"):
                            state["fin_t"] = time.monotonic()
                        if t == "hello_ok":
                            state["hello"] = m
                        elif t in ("final", "nomatch"):
                            state["got"] = m
                        elif t == "err" and m.get("code") != "bad_state":
                            state["got"] = m
                            if state["hello"] is None:
                                state["hello"] = m
                    else:
                        print(f"[{time.monotonic() - t0:6.3f}s] <- pcm {len(payload)} B")
        except (ConnectionError, OSError):
            state["eof"] = True

    rx_task = asyncio.create_task(rx())

    writer.write(P.encode_json({"t": "hello", "proto": args.proto, "device": args.sn,
                                "token": args.token, "app": "sim_client"}))
    await writer.drain()
    deadline = time.monotonic() + 3.0
    while state["hello"] is None and not state["eof"] and time.monotonic() < deadline:
        await asyncio.sleep(0.01)
    if state["hello"] is None:
        print("!! 未收到 hello_ok / err（超时或断开）")
        rx_task.cancel()
        writer.close()
        return 2
    if state["hello"].get("t") != "hello_ok":
        print(f"!! 握手失败: {state['hello']}")
        rx_task.cancel()
        writer.close()
        return 2

    rc = 0
    for k in range(args.repeat):
        sid = args.sid + k
        state["got"] = None
        state["ep_t"] = None
        state["fin_t"] = None
        wm = {"t": "wake", "sid": sid, "src": args.src}
        if args.interrupt:
            wm["interrupt"] = True
        if args.ww_ms > 0:
            # v0.4 oneshot：告知服务端本次流最前面的 ww_ms 毫秒是唤醒词，服务端会丢弃该段
            wm["ww"] = {"start": 0, "end": int(round(args.ww_ms * 16))}
        writer.write(P.encode_json(wm))
        await writer.drain()
        for fr in frames:
            writer.write(P.encode_pcm(fr))
            if args.realtime:
                await writer.drain()
                await asyncio.sleep(len(fr) / 32 / 1000.0)
        await writer.drain()

        tw = time.monotonic()
        while state["got"] is None and not state["eof"] and time.monotonic() - tw < args.timeout:
            await asyncio.sleep(0.01)
        res = state["got"]
        if res is None and not args.no_end and not state["eof"]:
            writer.write(P.encode_json({"t": "end", "sid": sid, "reason": args.end_reason}))
            await writer.drain()
            tw = time.monotonic()
            while state["got"] is None and not state["eof"] and time.monotonic() - tw < 1.0:
                await asyncio.sleep(0.01)
            res = state["got"]

        if res is None:
            print(f"!! sid={sid} 超时无结论")
            rc = 1
            continue
        if res.get("t") == "err":
            print(f"== sid={sid} err {res}")
            rc = 2
            continue
        if res.get("t") == "final":
            if args.ack:
                writer.write(P.encode_json({"t": "ack", "sid": sid, "cmd": res.get("cmd"),
                                            "ok": args.ack_ok, "err": "" if args.ack_ok else "exec_fail"}))
            if not args.no_end:
                writer.write(P.encode_json({"t": "end", "sid": sid, "reason": args.end_reason}))
            if args.ack or not args.no_end:
                await writer.drain()
            ep, fin = state.get("ep_t"), state.get("fin_t")
            tail = f" ep→final={(fin - ep) * 1000:.0f}ms" if (ep and fin) else ""
            print(f"== sid={sid} final cmd={res.get('cmd')} dsl={res.get('dsl')} risk={res.get('risk')} "
                  f"match={res.get('match')} score={res.get('score')} lat={res.get('lat')}{tail}")
        else:
            if not args.no_end:
                writer.write(P.encode_json({"t": "end", "sid": sid, "reason": args.end_reason}))
                await writer.drain()
            ep, fin = state.get("ep_t"), state.get("fin_t")
            tail = f" ep→final={(fin - ep) * 1000:.0f}ms" if (ep and fin) else ""
            print(f"== sid={sid} nomatch reason={res.get('reason')} text={res.get('text')!r} lat={res.get('lat')}{tail}")
        if args.gap > 0 and k + 1 < args.repeat:
            await asyncio.sleep(args.gap)

    await asyncio.sleep(0.1)
    rx_task.cancel()
    try:
        writer.close()
    except Exception:
        pass
    return rc


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="方案 B 模拟设备客户端（协议 v1）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--sn", default="SN-DEMO-0001")
    ap.add_argument("--token", default="0123456789abcdef")
    ap.add_argument("--proto", type=int, default=1)
    ap.add_argument("--wav", help="发送真实录音（16 kHz/mono/16-bit wav）")
    ap.add_argument("--raw", help="发送裸 PCM（s16le/16k/mono）")
    ap.add_argument("--tone", type=float, default=0.6, help="测试音时长秒（默认 0.6）")
    ap.add_argument("--freq", type=float, default=440.0)
    ap.add_argument("--amp", type=float, default=0.25)
    ap.add_argument("--tail", type=float, default=0.4, help="尾部静音秒（默认 0.4，触发端点）")
    ap.add_argument("--frame", type=int, default=P.PCM_FRAME_BYTES, help="PCM 帧字节（默认 1280=40ms）")
    ap.add_argument("--sid", type=int, default=1)
    ap.add_argument("--src", default="kws", choices=["kws", "tap"])
    ap.add_argument("--interrupt", action="store_true", help="wake 带 interrupt=true（打断播报/连续对话）")
    ap.add_argument("--ww-ms", type=float, default=0.0, help="oneshot：流开头唤醒词时长 ms（wake 带 ww{start:0,end}，服务端裁剪）")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--gap", type=float, default=0.0, help="多次会话间隔秒")
    ap.add_argument("--realtime", action="store_true", help="按 40ms 实时节奏发送")
    ap.add_argument("--no-end", action="store_true", help="不发 end")
    ap.add_argument("--end-reason", default="timeout", choices=["timeout", "max", "cancel"])
    ap.add_argument("--ack", action="store_true", help="收到 final 后回 ack")
    ap.add_argument("--ack-ok", action="store_true", default=True)
    ap.add_argument("--ack-fail", dest="ack_ok", action="store_false")
    ap.add_argument("--timeout", type=float, default=3.0, help="等最终结论秒数")
    return ap.parse_args(argv)


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(amain(parse_args())))
    except KeyboardInterrupt:
        raise SystemExit(130)
