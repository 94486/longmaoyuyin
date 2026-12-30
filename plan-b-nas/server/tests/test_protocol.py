"""协议 / 服务端集成测试（本地起真实 asyncio 服务，mock ASR）。

运行：在 plan-b-nas/server 下  python -m unittest discover -s tests -v
"""
import asyncio
import json
import logging
import os
import socket
import struct
import sys
import tempfile
import time
import unittest
import warnings
import wave
from unittest import mock

warnings.filterwarnings("ignore", category=ResourceWarning)
logging.getLogger("dingnas").setLevel(logging.CRITICAL)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import protocol as P                      # noqa: E402
from app.config import deep_merge                  # noqa: E402
from app.main import create_server                 # noqa: E402

CMDS = os.path.join(ROOT, "commands.json")
SN = "TESTDEV"
TOKEN = "0123456789abcdef"


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_cfg(**over):
    cfg = {
        "server": {"host": "127.0.0.1", "port": 0, "health_port": 0, "hb_s": 0.3,
                   "rx_timeout_s": 1.2, "hello_timeout_s": 0.5, "max_session_s": 20.0},
        "devices": [{"sn": SN, "token": TOKEN}],
        "asr": {"kind": "mock", "mock_text": "息屏", "mock_char_ms": 200.0},
        "vad": {"speech_db": -40.0, "min_speech_ms": 120.0, "silence_ms": 300.0,
                "early_enabled": False, "early_silence_ms": 160.0},
        "nlu": {"commands": CMDS, "contains_min_len": 3, "fuzzy_min_len": 4, "fuzzy_max_dist": 1},
        "log": {"dir": "", "save_audio": False, "audio_dir": ""},
    }
    return deep_merge(cfg, over)


class Client:
    def __init__(self, reader, writer):
        self.r = reader
        self.w = writer
        self.buf = P.FrameBuffer()
        self.q = []

    @classmethod
    async def connect(cls, port):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        return cls(r, w)

    def raw(self, data: bytes):
        self.w.write(data)

    def json(self, obj):
        self.w.write(P.encode_json(obj))

    def pcm(self, pcm: bytes):
        self.w.write(P.encode_pcm(pcm))

    async def flush(self):
        await self.w.drain()

    async def _fill(self, deadline):
        loop = asyncio.get_running_loop()
        rem = deadline - loop.time()
        if rem <= 0:
            raise asyncio.TimeoutError("recv timeout")
        chunk = await asyncio.wait_for(self.r.read(65536), rem)
        if not chunk:
            raise EOFError("closed")
        for ftype, payload in self.buf.feed(chunk):
            self.q.append((ftype, payload))

    async def recv(self, timeout=2.0, skip_ping=True):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            while not self.q:
                await self._fill(deadline)
            ftype, payload = self.q.pop(0)
            if ftype == P.TYPE_JSON:
                obj = json.loads(payload.decode("utf-8"))
                if skip_ping and obj.get("t") == "ping":
                    continue
                return obj
            return payload

    async def until(self, t, timeout=2.0):
        """读到 t 消息为止，返回 (msg, 之前的消息列表)。"""
        deadline = asyncio.get_running_loop().time() + timeout
        before = []
        while True:
            left = deadline - asyncio.get_running_loop().time()
            m = await self.recv(max(0.02, left))
            if isinstance(m, dict) and m.get("t") == t:
                return m, before
            before.append(m)

    async def expect_closed(self, timeout=2.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            try:
                await self._fill(deadline)
            except (EOFError, ConnectionError, asyncio.IncompleteReadError):
                return True

    def close(self):
        try:
            self.w.close()
        except Exception:
            pass


async def do_hello(c: Client, sn=SN, token=TOKEN, proto=1):
    c.json({"t": "hello", "proto": proto, "device": sn, "token": token, "app": "test"})
    await c.flush()
    m, _ = await c.until("hello_ok" if proto == 1 and sn == SN and token == TOKEN else "err")
    return m


async def send_audio(c: Client, speech_ms=600, silence_ms=400, amp=0.25, flush=True):
    pcm = b""
    if speech_ms > 0:
        pcm += P.make_tone_pcm(speech_ms, amp=amp)
    if silence_ms > 0:
        pcm += P.make_silence_pcm(silence_ms)
    for fr in P.iter_pcm_frames(pcm):
        c.pcm(fr)
    if flush:
        await c.flush()


class ServerCase(unittest.TestCase):
    def run_async(self, fn, **over):
        async def main():
            cfg = make_cfg(**over)
            srv = create_server(cfg)
            await srv.start()
            try:
                port = srv._tcp.sockets[0].getsockname()[1]
                hp = srv._http.sockets[0].getsockname()[1] if srv._http is not None else None
                await fn(port, hp, srv)
            finally:
                await srv.stop()

        asyncio.run(main())


# ------------------------------------------------------------------ 纯编解码
class TestCodec(unittest.TestCase):
    def test_frame_roundtrip_and_split(self):
        d1 = P.encode_json({"t": "ping", "ts": 7})
        d2 = P.encode_pcm(b"\x01\x00" * 640)
        blob = d1 + d2
        fb = P.FrameBuffer()
        out = fb.feed(blob[:3]) + fb.feed(blob[3:10]) + fb.feed(blob[10:])
        self.assertEqual([f[0] for f in out], [P.TYPE_JSON, P.TYPE_PCM])
        self.assertEqual(P.decode_json(out[0][1]), {"t": "ping", "ts": 7})
        self.assertEqual(len(out[1][1]), 1280)
        self.assertEqual(fb.pending(), 0)

    def test_invalid_lengths(self):
        for bad in (0, 1, P.MAX_FRAME + 1, 0xFFFFFFFF):
            with self.assertRaises(P.ProtocolError) as cm:
                P.decode_length(struct.pack(">I", bad))
            self.assertEqual(cm.exception.code, "bad_frame")

    def test_bad_json(self):
        with self.assertRaises(P.ProtocolError):
            P.decode_json(b"{oops")
        with self.assertRaises(P.ProtocolError):
            P.decode_json(b"[1,2,3]")
        with self.assertRaises(P.ProtocolError):
            P.decode_json(b"\xff\xfe")

    def test_encode_limits(self):
        with self.assertRaises(ValueError):
            P.encode_frame(P.TYPE_PCM, b"\x00" * P.MAX_FRAME)

    def test_tone_and_frames(self):
        pcm = P.make_tone_pcm(600)
        self.assertEqual(len(pcm), 19200)
        frames = P.iter_pcm_frames(pcm)
        self.assertEqual(len(frames), 15)
        self.assertTrue(all(len(f) == 1280 for f in frames))
        self.assertEqual(P.pcm_duration_ms(pcm), 600.0)


# ------------------------------------------------------------------ 连接级
class TestHandshake(ServerCase):
    def test_hello_ok_and_ping_pong(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            ok = await do_hello(c)
            self.assertEqual(ok, {"t": "hello_ok", "proto": 1, "server": "b0.4", "asr": "mock", "hb": 0.3, "two_pass": False})
            c.json({"t": "ping", "ts": 12345})
            await c.flush()
            pong, _ = await c.until("pong")
            self.assertEqual(pong["ts"], 12345)
            c.close()
        self.run_async(fn)

    def test_bad_token(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            m = await do_hello(c, token="wrongtoken000000")
            self.assertEqual(m["t"], "err")
            self.assertEqual(m["code"], "bad_token")
            self.assertTrue(await c.expect_closed())
        self.run_async(fn)

    def test_unknown_device(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            m = await do_hello(c, sn="OTHERDEV")
            self.assertEqual(m.get("code"), "bad_token")
            self.assertTrue(await c.expect_closed())
        self.run_async(fn)

    def test_bad_proto(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            m = await do_hello(c, proto=2)
            self.assertEqual(m.get("code"), "bad_proto")
            self.assertTrue(await c.expect_closed())
        self.run_async(fn)

    def test_bad_frame_length(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            c.raw(struct.pack(">I", 1))     # length < 2
            await c.flush()
            m = await c.recv()
            self.assertEqual((m["t"], m["code"]), ("err", "bad_frame"))
            self.assertTrue(await c.expect_closed())
        self.run_async(fn)

    def test_bad_json(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.raw(P.encode_frame(P.TYPE_JSON, b"{not a json"))
            await c.flush()
            m = await c.recv()
            self.assertEqual((m["t"], m["code"]), ("err", "bad_frame"))
            self.assertTrue(await c.expect_closed())
        self.run_async(fn)

    def test_hello_timeout(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            t0 = asyncio.get_running_loop().time()
            self.assertTrue(await c.expect_closed(timeout=2.0))
            self.assertGreater(asyncio.get_running_loop().time() - t0, 0.25)
        self.run_async(fn, server={"hello_timeout_s": 0.4})

    def test_bad_state_nonfatal_then_close(self):
        async def fn(port, hp, srv):
            # 1) 未 hello 就 wake → bad_state（不致命），随后 hello 仍可成功
            c = await Client.connect(port)
            c.json({"t": "wake", "sid": 1, "src": "kws"})
            await c.flush()
            m = await c.recv()
            self.assertEqual((m["t"], m["code"]), ("err", "bad_state"))
            ok = await do_hello(c)
            self.assertEqual(ok["t"], "hello_ok")
            c.close()

            # 2) 连续 3 次 bad_state → 断开
            c2 = await Client.connect(port)
            await do_hello(c2)
            for i in range(2):
                c2.json({"t": "ack", "sid": 999, "cmd": "x", "ok": True})
                await c2.flush()
                m = await c2.recv()
                self.assertEqual((m["t"], m["code"]), ("err", "bad_state"), f"第 {i + 1} 次")
            c2.json({"t": "ack", "sid": 999, "cmd": "x", "ok": True})
            await c2.flush()
            m = await c2.recv()
            self.assertEqual((m["t"], m["code"]), ("err", "bad_state"), "第 3 次")
            self.assertTrue(await c2.expect_closed())
        self.run_async(fn)

    def test_rx_timeout_closes_dead_client(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            t0 = asyncio.get_running_loop().time()
            self.assertTrue(await c.expect_closed(timeout=2.5))
            self.assertGreater(asyncio.get_running_loop().time() - t0, 0.35)
        self.run_async(fn, server={"hb_s": 0.2, "rx_timeout_s": 0.6})

    def test_unknown_type_and_unknown_t_ignored(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.raw(P.encode_frame(0x7F, b"abc"))
            c.json({"t": "whatever", "x": 1})
            c.json({"t": "ping", "ts": 5})
            await c.flush()
            pong, _ = await c.until("pong")
            self.assertEqual(pong["ts"], 5)
            c.close()
        self.run_async(fn)


# ------------------------------------------------------------------ 会话级
class TestSession(ServerCase):
    def test_hit_full_flow(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 17, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)

            final, before = await c.until("final")
            self.assertEqual(final["sid"], 17)
            self.assertEqual(final["text"], "息屏")
            self.assertEqual(final["cmd"], "screen_off")
            self.assertEqual(final["dsl"], ["screen.off"])
            self.assertEqual(final["risk"], "safe")
            self.assertEqual(final["match"], "exact")
            self.assertEqual(final["score"], 1.0)
            self.assertEqual(final["lat"]["ep"], 320)     # 8 × 40 ms 尾静音
            self.assertEqual(final["lat"]["asr"], 0)      # 未启用两遍
            self.assertEqual(final["lat"]["nlu"], 0)

            partials = [m for m in before if isinstance(m, dict) and m.get("t") == "partial"]
            # v0.4：wake 之后服务端先回一帧预反馈 partial{wake:true}（端侧可立即白闪/预亮；不带 text）
            self.assertEqual((partials[0].get("wake"), partials[0]["sid"], partials[0].get("text")), (True, 17, None))
            # 第一帧音频触发开口反馈 partial{sp:true}（文本为空），之后才是流式文本
            self.assertEqual(partials[1].get("sp"), True)
            self.assertEqual(partials[1]["text"], "")
            self.assertEqual(sum(1 for p in partials if "sp" in p), 1)
            texts = [p["text"] for p in partials if "sp" not in p and "wake" not in p]
            self.assertEqual(texts, ["息", "息屏", "息屏"])
            self.assertTrue(partials[-1].get("ep") is True)   # 端点信号在 final 之前
            self.assertFalse(any("ep" in p for p in partials[:-1]))
            self.assertEqual(final["lat"]["total"], final["lat"]["ep"] + final["lat"]["asr"] + final["lat"]["nlu"])

            # ack + end 收尾，连接仍可用
            c.json({"t": "ack", "sid": 17, "cmd": "screen_off", "ok": True, "err": ""})
            c.json({"t": "end", "sid": 17, "reason": "timeout"})
            c.json({"t": "ping", "ts": 77})
            await c.flush()
            pong, _ = await c.until("pong")
            self.assertEqual(pong["ts"], 77)
            c.close()
        self.run_async(fn)

    def test_two_pass_ep_feedback_then_final(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 5, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, before = await c.until("final")
            partials = [m for m in before if isinstance(m, dict) and m.get("t") == "partial"
                        and "sp" not in m and "wake" not in m]
            self.assertEqual([p["text"] for p in partials], ["把", "把屏", "把屏幕", "把屏幕"])
            self.assertTrue(partials[-1].get("ep") is True)
            self.assertEqual(final["text"], "把屏幕关掉")     # 第二遍结果覆盖第一遍
            self.assertEqual((final["cmd"], final["dsl"]), ("screen_off", ["screen.off"]))
            self.assertEqual(final["match"], "exact")
            c.close()
        self.run_async(fn, asr={"mock_text": "把屏幕", "mock_rescore_text": "把屏幕关掉"})

    def test_early_endpoint_on_exact_say(self):
        # 流式文本已是精确唯一说法「息屏」→ 尾静音 160 ms 即收尾（默认 300 ms）
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 21, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, before = await c.until("final")
            self.assertEqual(final["cmd"], "screen_off")
            self.assertEqual(final["lat"]["ep"], 160)       # 4 × 40 ms 尾静音
            partials = [m for m in before if isinstance(m, dict) and m.get("t") == "partial"]
            self.assertTrue(partials[-1].get("ep") is True)
            c.close()
        self.run_async(fn, vad={"early_enabled": True, "early_silence_ms": 160.0})

    def test_early_endpoint_not_applied_to_non_command(self):
        # 非命令文本不提前收尾，仍按 300 ms 尾静音
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 22, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            nm, _ = await c.until("nomatch")
            self.assertEqual(nm["lat"]["ep"], 320)
            c.close()
        self.run_async(fn, asr={"mock_text": "今天天气不错"},
                       vad={"early_enabled": True, "early_silence_ms": 160.0})

    def test_nomatch_no_rule(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 6, "src": "kws"})
            await send_audio(c, speech_ms=1300, silence_ms=400)
            nm, before = await c.until("nomatch")
            self.assertEqual(nm["sid"], 6)
            self.assertEqual(nm["text"], "今天天气不错")
            self.assertEqual(nm["reason"], "no_rule")
            self.assertEqual(nm["lat"]["ep"], 320)
            self.assertTrue(any(isinstance(m, dict) and m.get("t") == "partial" for m in before))
            c.close()
        self.run_async(fn, asr={"mock_text": "今天天气不错"})

    def test_nomatch_no_speech_on_end(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 7, "src": "kws"})
            await send_audio(c, speech_ms=0, silence_ms=600)
            c.json({"t": "end", "sid": 7, "reason": "timeout"})
            await c.flush()
            nm, before = await c.until("nomatch")
            self.assertEqual((nm["reason"], nm["text"], nm["sid"]), ("no_speech", "", 7))
            self.assertEqual(nm["lat"]["ep"], 0)
            parts = [m for m in before if isinstance(m, dict) and m.get("t") == "partial"]
            # v0.4：没开口时只有 wake 预反馈，没有 sp / ep / 流式文本
            self.assertEqual([p.get("wake") for p in parts], [True])
            c.close()
        self.run_async(fn)

    def test_end_flushes_before_endpoint(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 8, "src": "tap"})
            await send_audio(c, speech_ms=500, silence_ms=0)     # 没有尾静音，不触发端点
            c.json({"t": "ping", "ts": 1})
            await c.flush()
            _, before = await c.until("pong")
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            c.json({"t": "end", "sid": 8, "reason": "timeout"})
            await c.flush()
            final, _ = await c.until("final")
            self.assertEqual((final["sid"], final["cmd"], final["dsl"]), (8, "screen_off", ["screen.off"]))
            self.assertEqual(final["lat"]["ep"], 0)
            c.close()
        self.run_async(fn)

    def test_end_cancel_discards(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 9, "src": "kws"})
            await send_audio(c, speech_ms=500, silence_ms=0)
            c.json({"t": "end", "sid": 9, "reason": "cancel"})
            c.json({"t": "ping", "ts": 2})
            await c.flush()
            _, before = await c.until("pong")
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            c.close()
        self.run_async(fn)

    def test_audio_without_session_dropped(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            await send_audio(c, speech_ms=400, silence_ms=0)      # 无 wake → 丢弃
            c.json({"t": "ping", "ts": 3})
            await c.flush()
            pong, before = await c.until("pong")
            self.assertEqual(pong["ts"], 3)
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("partial", "final", "nomatch") for m in before))
            c.close()
        self.run_async(fn)

    def test_wake_replaces_active_session(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 1, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=0)       # 会话 1：只说一半
            c.json({"t": "wake", "sid": 2, "src": "kws"})          # 顶替
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, before = await c.until("final")
            self.assertEqual(final["sid"], 2)
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            # 顶替之后不应再出现旧 sid 的 partial
            c1_msgs = [m for m in before if isinstance(m, dict) and m.get("sid") == 1 and "ep" in m]
            self.assertEqual(c1_msgs, [])
            c.close()
        self.run_async(fn)

    def test_session_deadline(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 3, "src": "kws"})
            await send_audio(c, speech_ms=1200, silence_ms=0)      # 一直说，不出现尾静音
            final, _ = await c.until("final", timeout=3.0)
            self.assertEqual((final["sid"], final["cmd"]), (3, "screen_off"))
            self.assertEqual(final["lat"]["ep"], 0)
            # 会话已关闭：后续音频帧被忽略，不再有 final；end 静默接受
            await send_audio(c, speech_ms=600, silence_ms=400)
            c.json({"t": "end", "sid": 3, "reason": "timeout"})
            c.json({"t": "ping", "ts": 4})
            await c.flush()
            pong, before = await c.until("pong")
            self.assertEqual(pong["ts"], 4)
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            c.close()
        self.run_async(fn, server={"max_session_s": 0.7})

    def test_odd_and_oversize_pcm_dropped(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 9, "src": "kws"})
            c.pcm(b"\x01\x02\x03\x04\x05")          # 奇数字节 → 丢弃
            c.pcm(b"\x10\x00" * 2000)                # 4000 B > 3200 → 丢弃
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, _ = await c.until("final")
            self.assertEqual((final["sid"], final["cmd"]), (9, "screen_off"))
            c.close()
        self.run_async(fn)

    def test_wake_invalid_sid(self):
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": "abc", "src": "kws"})
            await c.flush()
            m = await c.recv()
            self.assertEqual((m["t"], m["code"]), ("err", "bad_state"))
            c.close()
        self.run_async(fn)


# ------------------------------------------------------------------ health / 日志
    def test_ep_partial_flushed_before_slow_rescore(self):
        # v2：端点 partial{ep} 必须在重识别之前真正到达端侧（不能被重识别堵在服务端写缓冲里）
        from app.asr import MockRecognizer
        orig = MockRecognizer.rescore

        def slow(self, pcm):
            time.sleep(0.25)
            return orig(self, pcm)

        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 31, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            loop = asyncio.get_running_loop()
            ep_at = final_at = None
            while True:
                m = await c.recv(timeout=2.0)
                if isinstance(m, dict) and m.get("t") == "partial" and m.get("ep"):
                    ep_at = loop.time()
                if isinstance(m, dict) and m.get("t") in ("final", "nomatch"):
                    final_at = loop.time()
                    final = m
                    break
            self.assertIsNotNone(ep_at)
            self.assertGreaterEqual(final_at - ep_at, 0.18)   # ep 先到，250 ms 后才 final
            self.assertTrue(final["sid"] == 31 and final["cmd"] == "screen_off")
            c.close()

        with mock.patch("app.asr.MockRecognizer.rescore", new=slow):
            self.run_async(fn, asr={"mock_text": "把屏幕", "mock_rescore_text": "把屏幕关掉"})

    def test_pong_responsive_while_rescore_running(self):
        # v2：结论重识别移到线程池后，事件循环保持响应——重识别进行中 ping/pong 仍及时
        from app.asr import MockRecognizer
        orig = MockRecognizer.rescore

        def slow(self, pcm):
            time.sleep(0.35)
            return orig(self, pcm)

        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 32, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            loop = asyncio.get_running_loop()
            t_ping = loop.time()
            c.json({"t": "ping", "ts": 4242})
            await c.flush()
            pong, before = await c.until("pong", timeout=1.0)
            t_pong = loop.time()
            self.assertEqual(pong["ts"], 4242)
            self.assertLess(t_pong - t_ping, 0.12)            # 不再被 350 ms 重识别阻塞
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            final, _ = await c.until("final", timeout=2.0)
            self.assertEqual(final["sid"], 32)
            self.assertEqual(final["cmd"], "screen_off")
            self.assertGreaterEqual(loop.time() - t_ping, 0.25)  # 但 final 确实等了重识别
            c.close()

        with mock.patch("app.asr.MockRecognizer.rescore", new=slow):
            self.run_async(fn, asr={"mock_text": "把屏幕", "mock_rescore_text": "把屏幕关掉"})

    def test_cancel_discards_pending_final(self):
        # 端点在生成 final 期间收到 end(cancel)：丢弃在途结论，之后继续可用
        from app.asr import MockRecognizer
        orig = MockRecognizer.rescore

        def slow(self, pcm):
            time.sleep(0.3)
            return orig(self, pcm)

        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 33, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            # 等到 partial{ep} 出现（重识别仍在后台跑）
            while True:
                m = await c.recv(timeout=1.0)
                if isinstance(m, dict) and m.get("t") == "partial" and m.get("ep"):
                    break
            c.json({"t": "end", "sid": 33, "reason": "cancel"})
            c.json({"t": "ping", "ts": 77})
            await c.flush()
            pong, before = await c.until("pong", timeout=0.5)
            self.assertEqual(pong["ts"], 77)
            self.assertFalse(any(isinstance(m, dict) and m.get("t") in ("final", "nomatch") for m in before))
            await asyncio.sleep(0.4)                          # 原重识别时长之后再确认没有滞后的 final
            c.json({"t": "ping", "ts": 78})
            await c.flush()
            pong2, before2 = await c.until("pong", timeout=0.5)
            self.assertEqual(pong2["ts"], 78)
            self.assertFalse(any(isinstance(m, dict) and m.get("sid") == 33 for m in before2 if isinstance(m, dict)))
            # 连接仍可用：下一句正常出结论
            c.json({"t": "wake", "sid": 34, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, _ = await c.until("final", timeout=2.0)
            self.assertEqual((final["sid"], final["cmd"]), (34, "screen_off"))
            c.close()

        with mock.patch("app.asr.MockRecognizer.rescore", new=slow):
            self.run_async(fn, asr={"mock_text": "把屏幕", "mock_rescore_text": "把屏幕关掉"})

    def test_new_wake_discards_pending_final_of_old_sid(self):
        # 上一会话还在生成 final 时来了新 wake：旧结论作废，只下发新会话的 final
        from app.asr import MockRecognizer
        orig = MockRecognizer.rescore

        def slow(self, pcm):
            time.sleep(0.3)
            return orig(self, pcm)

        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 40, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            while True:
                m = await c.recv(timeout=1.0)
                if isinstance(m, dict) and m.get("t") == "partial" and m.get("ep"):
                    break
            c.json({"t": "wake", "sid": 41, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, before = await c.until("final", timeout=2.0)
            self.assertEqual((final["sid"], final["cmd"]), (41, "screen_off"))
            self.assertFalse(any(isinstance(m, dict) and m.get("sid") == 40 and m.get("t") in ("final", "nomatch")
                                 for m in before))
            c.close()

        with mock.patch("app.asr.MockRecognizer.rescore", new=slow):
            self.run_async(fn, asr={"mock_text": "把屏幕", "mock_rescore_text": "把屏幕关掉"})

    # ---------------------------------------------------------- v0.4 原厂借鉴
    async def _wait_jsonl(self, directory, kind, sid, timeout=1.0):
        """等 jsonl 里出现指定 kind/sid 的记录（final 先于 session_end 落盘，需轮询）。"""
        path = os.path.join(directory, __import__("datetime").datetime.now().strftime("%Y-%m-%d") + ".jsonl")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    for ln in f:
                        try:
                            r = json.loads(ln)
                        except Exception:
                            continue
                        if r.get("kind") == kind and r.get("sid") == sid:
                            return r
            await asyncio.sleep(0.02)
        return None

    def test_wake_partial_prefeedback_and_oneshot_trim(self):
        # v0.4：wake 立刻回 partial{wake:true}；ww 指定唤醒词段（前 500 ms）被丢弃，不进 VAD/ASR/两遍缓存
        with tempfile.TemporaryDirectory() as tmp:
            async def fn(port, hp, srv):
                c = await Client.connect(port)
                await do_hello(c)
                c.json({"t": "wake", "sid": 41, "src": "kws", "ww": {"start": 0, "end": 8000}})
                await c.flush()
                m = await c.recv()
                self.assertEqual((m.get("t"), m.get("sid"), m.get("wake"), m.get("text")), ("partial", 41, True, None))
                # 500 ms 唤醒词段（跨 13 个 40 ms 帧：12×40 + 20 ms）+ 600 ms 命令 + 400 ms 尾静音
                await send_audio(c, speech_ms=500, silence_ms=0)
                await send_audio(c, speech_ms=600, silence_ms=400)
                final, before = await c.until("final")
                self.assertEqual((final["sid"], final["cmd"], final["text"]), (41, "screen_off", "息屏"))
                self.assertEqual(final["lat"]["ep"], 320)
                # 开口反馈出现在裁剪之后（前面 500 ms 未触发 sp）
                self.assertEqual(sum(1 for x in before if isinstance(x, dict) and x.get("sp")), 1)
                rec = await self._wait_jsonl(tmp, "session_end", 41)
                self.assertIsNotNone(rec)
                # 600 ms 语音 + 320 ms 尾静音（判端点即停）= 920 ms；未裁剪时会是 1420 ms
                self.assertEqual(rec["audio_ms"], 920)
                c.close()

            self.run_async(fn, log={"dir": tmp})

    def test_wake_ww_invalid_and_src_interrupt_logged(self):
        # v0.4：ww 非法（end<=start）不报错且不裁剪；src=tap / interrupt=true 原样入日志
        with tempfile.TemporaryDirectory() as tmp:
            async def fn(port, hp, srv):
                c = await Client.connect(port)
                await do_hello(c)
                c.json({"t": "wake", "sid": 51, "src": "tap", "interrupt": True, "ww": {"start": 10, "end": 5}})
                await c.flush()
                m = await c.recv()
                self.assertEqual((m.get("t"), m.get("wake")), ("partial", True))
                await send_audio(c, speech_ms=600, silence_ms=400)
                final, _ = await c.until("final")
                self.assertEqual((final["sid"], final["cmd"]), (51, "screen_off"))
                rec = await self._wait_jsonl(tmp, "session_start", 51)
                self.assertIsNotNone(rec)
                self.assertEqual((rec["src"], rec["interrupt"], rec["trim_samples"], rec["ww"]), ("tap", True, 0, None))
                end = await self._wait_jsonl(tmp, "session_end", 51)
                self.assertEqual(end["audio_ms"], 920)       # 600 语音 + 320 尾静音（未裁剪）
                c.close()

            self.run_async(fn, log={"dir": tmp})

    def test_wake_ww_trim_cap(self):
        # ww 跨度异常大（>10 s）时裁剪上限 10 s，不会把整段会话吃光；非数值字段忽略
        async def fn(port, hp, srv):
            c = await Client.connect(port)
            await do_hello(c)
            c.json({"t": "wake", "sid": 52, "src": "kws", "ww": {"start": 0, "end": 99999999}})
            await c.flush()
            m = await c.recv()
            self.assertEqual(m.get("wake"), True)
            conn = [x for x in srv._conns if x.device == SN][0]
            self.assertEqual(conn.session.wake_trim_total, 160000)
            c.json({"t": "wake", "sid": 53, "src": "kws", "ww": {"start": "0", "end": "8000"}})
            await c.flush()
            await c.recv()
            conn = [x for x in srv._conns if x.device == SN][0]
            self.assertEqual(conn.session.wake_trim_total, 0)
            c.close()

        self.run_async(fn)


class TestHealthAndLogs(ServerCase):
    def test_health_http(self):
        hp = free_port()

        async def fn(port, real_hp, srv):
            self.assertEqual(real_hp, hp)
            r, w = await asyncio.open_connection("127.0.0.1", hp)
            w.write(b"GET /health HTTP/1.1\r\nHost: nas\r\n\r\n")
            await w.drain()
            data = await asyncio.wait_for(r.read(), 2.0)
            head, _, body = data.partition(b"\r\n\r\n")
            self.assertTrue(head.startswith(b"HTTP/1.1 200"))
            h = json.loads(body.decode("utf-8"))
            self.assertTrue(h["ok"])
            self.assertEqual(h["server"], "b0.4")
            self.assertEqual(h["asr"], "mock")
            self.assertEqual(h["two_pass"], False)
            self.assertEqual(h["sessions"], 0)
            self.assertEqual(h["nlu"]["cmds"], 21)
            w.close()

            r2, w2 = await asyncio.open_connection("127.0.0.1", hp)
            w2.write(b"GET /nope HTTP/1.1\r\nHost: nas\r\n\r\n")
            await w2.drain()
            data2 = await asyncio.wait_for(r2.read(), 2.0)
            self.assertTrue(data2.startswith(b"HTTP/1.1 404"))
            w2.close()

        self.run_async(fn, server={"health_port": hp})

    def test_jsonl_log_and_save_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = os.path.join(tmp, "logs")
            audio_dir = os.path.join(tmp, "audio")

            async def fn(port, hp, srv):
                c = await Client.connect(port)
                await do_hello(c)
                c.json({"t": "wake", "sid": 11, "src": "kws"})
                await send_audio(c, speech_ms=600, silence_ms=400)
                final, _ = await c.until("final")
                c.json({"t": "ack", "sid": 11, "cmd": final["cmd"], "ok": True, "err": ""})
                c.json({"t": "end", "sid": 11, "reason": "timeout"})
                await c.flush()
                await asyncio.sleep(0.1)
                c.close()

            self.run_async(fn, log={"dir": log_dir, "save_audio": True, "audio_dir": audio_dir})

            files = os.listdir(log_dir)
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].endswith(".jsonl"))
            with open(os.path.join(log_dir, files[0]), "r", encoding="utf-8") as f:
                records = [json.loads(line) for line in f if line.strip()]
            kinds = [r["kind"] for r in records]
            for k in ("server_start", "hello", "session_start", "result", "session_end", "ack"):
                self.assertIn(k, kinds)
            res = [r for r in records if r["kind"] == "result"][0]
            self.assertEqual((res["cmd"], res["dsl"], res["match"], res["sid"]), ("screen_off", ["screen.off"], "exact", 11))
            self.assertEqual(res["lat"]["ep"], 320)
            self.assertEqual(res["audio_ms"], 920)   # 600 ms 语音 + 320 ms 尾静音（端点后不再收帧）

            wavs = [f for f in os.listdir(audio_dir) if f.endswith(".wav")]
            self.assertEqual(len(wavs), 1)
            with wave.open(os.path.join(audio_dir, wavs[0]), "rb") as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 16000))
                self.assertEqual(w.getnframes(), 920 * 16)


class TestAdmin(ServerCase):
    """L1 设备管理页 / 注册表 / 热生效（启用、禁用、轮换 token、踢下线、删除）。"""

    async def _req(self, port, method, path, body=None, pw=None):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        data = b"" if body is None else json.dumps(body).encode("utf-8")
        lines = [f"{method} {path} HTTP/1.1", "Host: nas", "Connection: close"]
        if pw is not None:
            lines.append(f"X-Admin-Password: {pw}")
        if body is not None:
            lines += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
        w.write(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + data)
        await w.drain()
        raw = await asyncio.wait_for(r.read(), 3.0)
        w.close()
        head, _, payload = raw.partition(b"\r\n\r\n")
        return int(head.split(b" ")[1]), payload

    async def _connect_sn(self, port, sn, token):
        c = await Client.connect(port)
        c.json({"t": "hello", "proto": 1, "device": sn, "token": token, "app": "b-test"})
        await c.flush()
        return c

    def test_admin_auth_and_overview(self):
        ap = free_port()

        async def fn(port, hp, srv):
            st, body = await self._req(ap, "GET", "/")
            self.assertEqual(st, 200)
            self.assertIn("NAS 管理", body.decode("utf-8"))
            st, _ = await self._req(ap, "GET", "/api/overview")
            self.assertEqual(st, 401)
            st, _ = await self._req(ap, "GET", "/api/overview", pw="wrong")
            self.assertEqual(st, 401)
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            self.assertEqual(st, 200)
            ov = json.loads(body)
            self.assertEqual(ov["server"]["version"], "b0.4")
            self.assertTrue(ov["server"]["registry"])
            self.assertEqual([d["sn"] for d in ov["devices"]], [SN])
            self.assertFalse(ov["devices"][0]["online"])
            st, body = await self._req(ap, "GET", "/api/activity?limit=5", pw="pw123")
            self.assertEqual(st, 200)
            self.assertIsInstance(json.loads(body)["items"], list)

        with tempfile.TemporaryDirectory() as tmp:
            self.run_async(fn, admin={"enabled": True, "host": "127.0.0.1", "port": ap, "password": "pw123",
                                      "registry": os.path.join(tmp, "devices.json")})

    def test_admin_device_lifecycle(self):
        ap = free_port()

        async def fn(port, hp, srv):
            reg_path = srv.registry.path
            # 添加设备（返回一次性完整 token）；重复 SN 409；非法 SN 400
            st, body = await self._req(ap, "POST", "/api/devices", {"sn": "SN2", "name": "客厅"}, pw="pw123")
            self.assertEqual(st, 200)
            tok = json.loads(body)["token"]
            self.assertEqual(len(tok), 16)
            st, _ = await self._req(ap, "POST", "/api/devices", {"sn": "SN2"}, pw="pw123")
            self.assertEqual(st, 409)
            st, _ = await self._req(ap, "POST", "/api/devices", {"sn": "a b"}, pw="pw123")
            self.assertEqual(st, 400)

            c = await self._connect_sn(port, "SN2", tok)
            await c.until("hello_ok")
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            d = [x for x in json.loads(body)["devices"] if x["sn"] == "SN2"][0]
            self.assertTrue(d["online"])
            self.assertEqual((d["name"], d["app"]), ("客厅", "b-test"))

            # 会话结果进入「最近结果」
            c.json({"t": "wake", "sid": 7, "src": "kws"})
            await send_audio(c, speech_ms=600, silence_ms=400)
            final, _ = await c.until("final")
            self.assertEqual(final["cmd"], "screen_off")
            c.json({"t": "ack", "sid": 7, "cmd": "screen_off", "ok": True, "err": ""})
            c.json({"t": "end", "sid": 7, "reason": "timeout"})
            await c.flush()
            await asyncio.sleep(0.05)
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            d = [x for x in json.loads(body)["devices"] if x["sn"] == "SN2"][0]
            self.assertEqual((d["last_result"]["cmd"], d["last_result"]["text"]), ("screen_off", "息屏"))

            # 禁用：在线连接收到 err disabled 并断开；重连被拒；注册表落盘 enabled=false
            st, _ = await self._req(ap, "POST", "/api/devices/SN2/disable", pw="pw123")
            self.assertEqual(st, 200)
            m, _ = await c.until("err")
            self.assertEqual(m["code"], "disabled")
            await c.expect_closed()
            c2 = await self._connect_sn(port, "SN2", tok)
            m2, _ = await c2.until("err")
            self.assertEqual(m2["code"], "disabled")
            await c2.expect_closed()
            with open(reg_path, "r", encoding="utf-8") as f:
                rec = [x for x in json.load(f)["devices"] if x["sn"] == "SN2"][0]
            self.assertFalse(rec["enabled"])

            # 启用：恢复接入
            st, _ = await self._req(ap, "POST", "/api/devices/SN2/enable", pw="pw123")
            self.assertEqual(st, 200)
            c3 = await self._connect_sn(port, "SN2", tok)
            await c3.until("hello_ok")

            # 轮换 token：在线连接被踢（bad_token），旧 token 失效，新 token 可连
            st, body = await self._req(ap, "POST", "/api/devices/SN2/token", pw="pw123")
            self.assertEqual(st, 200)
            tok2 = json.loads(body)["token"]
            self.assertNotEqual(tok, tok2)
            m3, _ = await c3.until("err")
            self.assertEqual(m3["code"], "bad_token")
            await c3.expect_closed()
            c4 = await self._connect_sn(port, "SN2", tok)
            m4, _ = await c4.until("err")
            self.assertEqual(m4["code"], "bad_token")
            c5 = await self._connect_sn(port, "SN2", tok2)
            await c5.until("hello_ok")
            c5.close()

            # 重命名
            st, _ = await self._req(ap, "POST", "/api/devices/SN2/rename", {"name": "书房"}, pw="pw123")
            self.assertEqual(st, 200)
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            d = [x for x in json.loads(body)["devices"] if x["sn"] == "SN2"][0]
            self.assertEqual(d["name"], "书房")

            # 删除：表里消失，token 失效
            st, _ = await self._req(ap, "DELETE", "/api/devices/SN2", pw="pw123")
            self.assertEqual(st, 200)
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            self.assertEqual([x["sn"] for x in json.loads(body)["devices"]], [SN])
            c6 = await self._connect_sn(port, "SN2", tok2)
            m6, _ = await c6.until("err")
            self.assertEqual(m6["code"], "bad_token")
            c.close()

        with tempfile.TemporaryDirectory() as tmp:
            self.run_async(fn, admin={"enabled": True, "host": "127.0.0.1", "port": ap, "password": "pw123",
                                      "registry": os.path.join(tmp, "devices.json")})

    def test_admin_registry_import_and_disabled(self):
        ap = free_port()
        with tempfile.TemporaryDirectory() as tmp:
            reg_path = os.path.join(tmp, "devices.json")
            with open(reg_path, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "devices": [
                    {"sn": "P1", "name": "旧的", "token": "aaaaaaaaaaaaaaaa", "enabled": False,
                     "created_at": "2026-12-01T10:00:00+08:00"}]}, f)

            async def fn(port, hp, srv):
                c = await self._connect_sn(port, "P1", "aaaaaaaaaaaaaaaa")
                m, _ = await c.until("err")
                self.assertEqual(m["code"], "disabled")
                c.close()
                c2 = await Client.connect(port)
                await do_hello(c2)          # config.devices 的 TESTDEV 被导入注册表且可用
                c2.close()
                await asyncio.sleep(0.05)
                with open(reg_path, "r", encoding="utf-8") as f:
                    sns = {x["sn"]: x for x in json.load(f)["devices"]}
                self.assertIn(SN, sns)
                self.assertEqual((sns["P1"]["name"], sns["P1"]["enabled"]), ("旧的", False))

            self.run_async(fn, admin={"enabled": True, "host": "127.0.0.1", "port": ap,
                                      "password": "pw123", "registry": reg_path})

    def test_diag_from_hello_and_ping_in_overview(self):
        # v0.4：hello / ping 可带 diag（麦克风电平/丢帧/KWS 耗时），管理页 overview 可见；白名单过滤未知字段
        ap = free_port()

        async def fn(port, hp, srv):
            c = await Client.connect(port)
            c.json({"t": "hello", "proto": 1, "device": SN, "token": TOKEN, "app": "b-test",
                    "diag": {"mic_rms_db": -45.24, "dropped": 0, "clips": 1, "kws_avg_ms": 21.25, "evil": "x"}})
            await c.flush()
            await c.until("hello_ok")
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            self.assertEqual(st, 200)
            d = json.loads(body)["devices"][0]
            self.assertEqual(d["diag"], {"mic_rms_db": -45.2, "dropped": 0.0, "clips": 1.0, "kws_avg_ms": 21.2})
            self.assertTrue(d["diag_ts"])
            # ping 顺带更新 diag（只认数值；字符串/NaN 忽略）
            c.json({"t": "ping", "ts": 9, "diag": {"mic_rms_db": -50, "kws_util_pct": 42.0, "clips": "bad"}})
            await c.flush()
            pong, _ = await c.until("pong")
            self.assertEqual(pong["ts"], 9)
            await asyncio.sleep(0.05)
            st, body = await self._req(ap, "GET", "/api/overview", pw="pw123")
            d = json.loads(body)["devices"][0]
            self.assertEqual(d["diag"], {"mic_rms_db": -50.0, "kws_util_pct": 42.0})
            c.close()

        with tempfile.TemporaryDirectory() as tmp:
            self.run_async(fn, admin={"enabled": True, "host": "127.0.0.1", "port": ap, "password": "pw123",
                                      "registry": os.path.join(tmp, "devices.json")})


if __name__ == "__main__":
    unittest.main()
