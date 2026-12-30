"""方案 B 通信稳定性 / 响应及时性压测（端到端，真实 TCP）。

默认在进程内起一个 mock 识别服务端（快速、确定），也可指定 --external 打已在运行的服务端
（真实模型或 mock 均可，测半开/断开/重连/错误帧/并发会话下心跳时延等与识别无关的项）。

用法（在 plan-b-nas/server 下）：
  python tests/net_stability.py
  python tests/net_stability.py --external --host 127.0.0.1 --port 8765 --health-port 8766 --token 0123456789abcdef

场景：
  1. 心跳 RTT（空闲）
  2. 半开连接（hello 后不再发任何帧）→ 服务端应在 rx_timeout 后踢掉
  3. 会话中 RST 突然断开 → 服务端会话/连接计数归零、服务不崩
  4. 重连风暴（串行 + 并发 hello/close）→ 全部握手成功、无残留连接
  5. 错误帧/错 token/异常 PCM 隔离 → 不拖垮服务，正常客户端不受影响
  6. 并发会话 + 心跳响应及时性（in-process 用慢重识别 mock 放大；有 2-3 台并发能力验证意义）
退出码：0 全部通过；1 有失败项。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import struct
import sys
import tempfile
import time
import warnings
from unittest import mock

warnings.filterwarnings("ignore", category=ResourceWarning)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import protocol as P  # noqa: E402
from app.asr import MockRecognizer  # noqa: E402

CMDS = os.path.join(ROOT, "commands.json")
SN = "SN-DEMO-0001"
TOKEN = "0123456789abcdef"


def pct(vals, p):
    if not vals:
        return float("nan")
    s = sorted(vals)
    k = max(0, min(len(s) - 1, int(round(p * (len(s) - 1)))))
    return s[k]


class Client:
    """最小协议客户端：自动回 pong、后台读循环，消息入队。"""

    def __init__(self, host, port, sn=None, token=None):
        self.host, self.port = host, port
        self.sn, self.token = sn or SN, token or TOKEN
        self.q: asyncio.Queue = asyncio.Queue()
        self.buf = P.FrameBuffer()
        self.r = self.w = None
        self.rx_task = None

    def send_json(self, obj):
        self.w.write(P.encode_json(obj))

    def send_pcm(self, pcm):
        self.w.write(P.encode_pcm(pcm))

    async def flush(self):
        await self.w.drain()

    async def connect(self, timeout=3.0):
        self.r, self.w = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), timeout)
        sock = self.w.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.rx_task = asyncio.create_task(self._rx())
        self.send_json({"t": "hello", "proto": 1, "device": self.sn, "token": self.token, "app": "stability"})
        await self.flush()
        m, _ = await self.until("hello_ok", timeout=timeout)
        return m

    async def _rx(self):
        try:
            while True:
                chunk = await self.r.read(65536)
                if not chunk:
                    break
                for ftype, payload in self.buf.feed(chunk):
                    if ftype != P.TYPE_JSON:
                        continue
                    m = json.loads(payload.decode("utf-8"))
                    if m.get("t") == "ping":
                        self.send_json({"t": "pong", "ts": m.get("ts")})
                        try:
                            await self.flush()
                        except Exception:  # noqa: BLE001
                            pass
                        continue
                    self.q.put_nowait(m)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self.q.put_nowait({"t": "__eof__"})

    async def recv(self, timeout=2.0):
        m = await asyncio.wait_for(self.q.get(), timeout)
        if m.get("t") == "__eof__":
            raise EOFError("eof")
        return m

    async def until(self, t, timeout=2.0):
        deadline = time.perf_counter() + timeout
        before = []
        while True:
            left = deadline - time.perf_counter()
            if left <= 0:
                raise asyncio.TimeoutError(f"wait {t}")
            m = await self.recv(left)
            if m.get("t") == t:
                return m, before
            before.append(m)

    def hard_close(self):
        """RST 式硬断开（SO_LINGER 0）。"""
        try:
            sock = self.w.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        except Exception:  # noqa: BLE001
            pass
        self.close()

    def close(self):
        if self.rx_task is not None:
            self.rx_task.cancel()
        try:
            self.w.close()
        except Exception:  # noqa: BLE001
            pass


def audio_frames(speech_ms=600, silence_ms=400):
    pcm = P.make_tone_pcm(speech_ms) + P.make_silence_pcm(silence_ms)
    return P.iter_pcm_frames(pcm)


async def send_wake_audio(c: Client, sid=1, realtime=False):
    c.send_json({"t": "wake", "sid": sid, "src": "kws"})
    await c.flush()
    for fr in audio_frames():
        c.send_pcm(fr)
        if realtime:
            await c.flush()
            await asyncio.sleep(len(fr) / 32.0 / 1000.0)
    await c.flush()


async def http_health(host, port):
    r, w = await asyncio.wait_for(asyncio.open_connection(host, port), 2.0)
    try:
        w.write(f"GET /health HTTP/1.0\r\nHost: {host}\r\n\r\n".encode())
        await w.drain()
        data = await asyncio.wait_for(r.read(), 2.0)
        _, _, body = data.partition(b"\r\n\r\n")
        return json.loads(body.decode("utf-8"))
    finally:
        w.close()


class Runner:
    def __init__(self, args, srv=None, port=0, health_port=0):
        self.args = args
        self.srv = srv
        self.port = port
        self.health_port = health_port
        self.results = []

    def record(self, name, ok, detail):
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    async def new_client(self):
        c = Client(self.args.host, self.port, token=self.args.token)
        await c.connect()
        return c

    async def health(self):
        if self.srv is not None:
            return self.srv.health()
        try:
            return await http_health(self.args.host, self.health_port)
        except Exception:  # noqa: BLE001
            return {}

    async def wait_connected(self, want=0, timeout=2.0, sessions=None):
        t_end = time.perf_counter() + timeout
        last = {}
        while time.perf_counter() < t_end:
            last = await self.health()
            ok_conn = last.get("connected") == want
            ok_ses = sessions is None or last.get("sessions") == sessions
            if ok_conn and ok_ses:
                return True, last
            await asyncio.sleep(0.05)
        return False, last

    # ------------------------------------------------------------------ 1
    async def t_heartbeat(self):
        c = await self.new_client()
        try:
            rtts = []
            for i in range(10):
                t0 = time.perf_counter()
                c.send_json({"t": "ping", "ts": 1000 + i})
                await c.flush()
                m, _ = await c.until("pong", timeout=1.0)
                assert m.get("ts") == 1000 + i, f"pong ts mismatch: {m}"
                rtts.append((time.perf_counter() - t0) * 1000)
                await asyncio.sleep(0.15)
            mx = max(rtts)
            ok = pct(rtts, 0.5) < 30 and pct(rtts, 0.95) < 100
            self.record("heartbeat", ok, f"10× ping RTT P50={pct(rtts,0.5):.1f}ms P95={pct(rtts,0.95):.1f}ms max={mx:.1f}ms")
        finally:
            c.close()
            await asyncio.sleep(0.1)

    # ------------------------------------------------------------------ 2
    async def t_half_open(self):
        r, w = await asyncio.wait_for(asyncio.open_connection(self.args.host, self.port), 3.0)
        w.write(P.encode_json({"t": "hello", "proto": 1, "device": SN, "token": TOKEN, "app": "halfopen"}))
        await w.drain()
        buf = P.FrameBuffer()
        while True:
            chunk = await asyncio.wait_for(r.read(4096), 2.0)
            if not chunk:
                self.record("half_open", False, "server closed before hello_ok")
                w.close()
                return
            msgs = [json.loads(pl.decode()) for ft, pl in buf.feed(chunk) if ft == P.TYPE_JSON]
            if any(m.get("t") == "hello_ok" for m in msgs):
                break
        t0 = time.perf_counter()  # 此后不再发任何帧、也不回 pong
        closed = False
        while time.perf_counter() - t0 < 12.0:
            try:
                chunk = await asyncio.wait_for(r.read(4096), 12.0)
            except asyncio.TimeoutError:
                break
            if not chunk:
                closed = True
                break
        dt = time.perf_counter() - t0
        w.close()
        expect_max = 2.5 if self.srv is not None else 8.5
        ok = closed and 0.5 <= dt <= expect_max
        self.record("half_open", ok, f"server closed after {dt:.2f}s (expect ≤{expect_max}s)")
        await asyncio.sleep(0.1)

    # ------------------------------------------------------------------ 3
    async def t_rst_mid_session(self):
        for i in range(4):
            c = await self.new_client()
            await send_wake_audio(c, sid=100 + i)
            await asyncio.sleep(0.05)
            c.hard_close()  # 会话进行中 RST
            await asyncio.sleep(0.05)
        ok, h = await self.wait_connected(want=0, timeout=2.0, sessions=0)
        self.record("rst_mid_session", ok, f"after 4× RST: connected={h.get('connected')} sessions={h.get('sessions')}")

    # ------------------------------------------------------------------ 4
    async def t_reconnect_storm(self):
        errs = []
        for i in range(20):
            c = Client(self.args.host, self.port)
            try:
                await c.connect(timeout=2.0)
            except Exception as e:  # noqa: BLE001
                errs.append(repr(e))
            finally:
                c.close()
        # 并发 8 条同时握手
        async def one():
            c = Client(self.args.host, self.port)
            try:
                await c.connect(timeout=3.0)
            finally:
                c.close()

        res = await asyncio.gather(*[one() for _ in range(8)], return_exceptions=True)
        errs += [repr(x) for x in res if isinstance(x, Exception)]
        ok, h = await self.wait_connected(want=0, timeout=2.5)
        self.record("reconnect_storm", ok and not errs,
                    f"28 次握手失败 {len(errs)}；残留 connected={h.get('connected')}" + (f" errs={errs[:2]}" if errs else ""))

    # ------------------------------------------------------------------ 5
    async def t_error_isolation(self):
        # 错 token：err bad_token 并断开
        r, w = await asyncio.open_connection(self.args.host, self.port)
        w.write(P.encode_json({"t": "hello", "proto": 1, "device": SN, "token": "ffffffffffffffff", "app": "err"}))
        await w.drain()
        data = await asyncio.wait_for(r.read(4096), 1.5)
        bad_token_ok = b"bad_token" in data
        w.close()

        # 坏帧长度（length=1 非法）→ 服务端回 bad_frame 并断开
        r2, w2 = await asyncio.open_connection(self.args.host, self.port)
        w2.write(struct.pack(">I", 1))
        await w2.drain()
        data2 = await asyncio.wait_for(r2.read(4096), 1.5)
        bad_frame_ok = b"bad_frame" in data2
        w2.close()

        # 坏 JSON → bad_frame
        r3, w3 = await asyncio.open_connection(self.args.host, self.port)
        w3.write(P.encode_frame(P.TYPE_JSON, b"{not json"))
        await w3.drain()
        data3 = await asyncio.wait_for(r3.read(4096), 1.5)
        bad_json_ok = b"bad_frame" in data3
        w3.close()

        # 正常客户端：会话中奇数 PCM + 未知帧类型 + 未知 t → 都被容忍，后续 ping 正常
        c = await self.new_client()
        tolerant = False
        try:
            c.send_json({"t": "wake", "sid": 500, "src": "kws"})
            c.w.write(P.encode_pcm(b"\x01\x02\x03"))            # 奇数字节 PCM → 丢弃
            c.w.write(P.encode_frame(0x7F, b"junk"))            # 未知帧类型 → 忽略
            c.send_json({"t": "weird_unknown", "x": 1})         # 未知 t → 忽略
            c.send_json({"t": "ping", "ts": 9001})
            await c.flush()
            m, _ = await c.until("pong", timeout=1.5)
            tolerant = m.get("ts") == 9001
        finally:
            c.close()

        ok, h = await self.wait_connected(want=0, timeout=1.5)
        self.record("error_isolation", all([bad_token_ok, bad_frame_ok, bad_json_ok, tolerant, ok]),
                    f"bad_token={bad_token_ok} bad_frame={bad_frame_ok} bad_json={bad_json_ok} tolerant={tolerant} healthy={ok}")

    # ------------------------------------------------------------------ 6
    async def t_concurrent_sessions(self):
        realtime = self.srv is None  # 外部真实服务端：按实时节奏发，避免一次灌完阻塞
        clients = [Client(self.args.host, self.port) for _ in range(3)]
        for c in clients:
            await c.connect()
        try:
            # a、b 同时说话（两句并发会话）；c 持续 ping 观测心跳响应
            t_end = time.perf_counter() + 1.6
            pongs = []

            async def pinger():
                k = 0
                while time.perf_counter() < t_end:
                    t0 = time.perf_counter()
                    clients[2].send_json({"t": "ping", "ts": 5000 + k})
                    await clients[2].flush()
                    try:
                        m, _ = await clients[2].until("pong", timeout=0.5)
                        pongs.append((time.perf_counter() - t0) * 1000)
                    except Exception:  # noqa: BLE001
                        pongs.append(9999.0)
                    k += 1
                    await asyncio.sleep(0.05)

            async def talker(c, sid):
                await send_wake_audio(c, sid=sid, realtime=realtime)
                deadline = time.perf_counter() + 3.0
                while True:
                    left = deadline - time.perf_counter()
                    if left <= 0:
                        raise asyncio.TimeoutError("no conclusion")
                    m = await c.recv(left)
                    if m.get("t") in ("final", "nomatch"):
                        return m

            done = await asyncio.wait_for(asyncio.gather(
                talker(clients[0], 601), talker(clients[1], 602), pinger(), return_exceptions=False), timeout=4.0)
            got = done[:2]
            deadline = time.perf_counter() + 2.0
            while len(pongs) < 3 and time.perf_counter() < deadline:
                await asyncio.sleep(0.02)
            mx = max(pongs) if pongs else 9999.0
            ok = (got[0].get("sid") == 601 and got[1].get("sid") == 602
                  and got[0].get("t") in ("final", "nomatch") and got[1].get("t") in ("final", "nomatch")
                  and len(pongs) >= 3 and mx < 150)
            self.record("concurrent_sessions", ok,
                        f"2 路会话均出结论={got[0].get('t')}/{got[1].get('t')}；重识别期间 ping {len(pongs)} 次 "
                        f"P50={pct(pongs,0.5):.0f}ms max={mx:.0f}ms")
        finally:
            for c in clients:
                c.close()
            await asyncio.sleep(0.1)

    async def run(self):
        print(f"== 目标 {self.args.host}:{self.port}" + ("（进程内 mock 服务端）" if self.srv else "（外部服务端）"))
        await self.t_heartbeat()
        await self.t_half_open()
        await self.t_rst_mid_session()
        await self.t_reconnect_storm()
        await self.t_error_isolation()
        if self.srv is not None:
            # 慢重识别放大：验证重识别进行时事件循环仍能及时回心跳、两路会话互不阻塞
            orig = MockRecognizer.rescore

            def slow(self_rec, pcm):
                time.sleep(0.25)
                return orig(self_rec, pcm)

            with mock.patch("app.asr.MockRecognizer.rescore", new=slow):
                await self.t_concurrent_sessions()
        else:
            await self.t_concurrent_sessions()
        bad = [r for r in self.results if not r[1]]
        print(f"== {len(self.results) - len(bad)}/{len(self.results)} 通过")
        return 0 if not bad else 1


def build_local_server(host="127.0.0.1"):
    from app.config import DEFAULTS, deep_merge
    from app.main import create_server

    cfg = deep_merge(DEFAULTS, {
        "server": {"host": "127.0.0.1", "port": 0, "health_port": 0, "hb_s": 0.3,
                   "rx_timeout_s": 1.2, "hello_timeout_s": 0.5, "max_session_s": 5.0,
                   "drain_timeout_s": 0.5},
        "devices": [{"sn": SN, "token": TOKEN}],
        "asr": {"kind": "mock", "mock_text": "把屏幕", "mock_char_ms": 200.0,
                "mock_rescore_text": "把屏幕关掉"},
        "vad": {"speech_db": -40.0, "min_speech_ms": 120.0, "silence_ms": 300.0,
                "early_enabled": False, "early_silence_ms": 160.0},
        "nlu": {"commands": CMDS},
        "log": {"dir": "", "save_audio": False},
    })
    return create_server(cfg)


async def amain(args) -> int:
    if args.external:
        return await Runner(args, port=args.port, health_port=args.health_port).run()
    srv = build_local_server()
    await srv.start()
    try:
        port = srv._tcp.sockets[0].getsockname()[1]
        hp = srv._http.sockets[0].getsockname()[1] if srv._http is not None else 0
        args.host = "127.0.0.1"
        return await Runner(args, srv=srv, port=port, health_port=hp).run()
    finally:
        await srv.stop()


def parse_args(argv=None):
    global TOKEN, SN
    ap = argparse.ArgumentParser(description="方案 B 通信稳定性 / 响应及时性压测")
    ap.add_argument("--external", action="store_true", help="打外部已启动的服务端（否则进程内起 mock 服务端）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--health-port", type=int, default=8766)
    ap.add_argument("--sn", default=SN)
    ap.add_argument("--token", default=TOKEN)
    a = ap.parse_args(argv)
    TOKEN = a.token
    SN = a.sn
    return a


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(amain(parse_args())))
    except KeyboardInterrupt:
        raise SystemExit(130)
