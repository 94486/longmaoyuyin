"""asyncio TCP 接入层：帧读写、hello/token 鉴权、心跳、会话分发、HTTP /health、JSONL 日志。"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import socket
import time
import wave
from datetime import datetime
from typing import List, Optional, Set

from . import protocol as P
from .asr import Recognizer
from .nlu import Nlu
from .session import MAX_WAKE_TRIM_SAMPLES, Session, SessionConfig
from .vad import VadConfig

log = logging.getLogger("dingnas.net")


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _hb_value(v: float):
    return int(v) if float(v).is_integer() else float(v)


# v0.4 端侧诊断上报白名单：hello / ping 可带 diag{...}，只收这几个数值字段（防任意 JSON 灌进管理页）
_DIAG_FIELDS = ("mic_rms_db", "mic_peak_db", "dropped", "clips", "kws_avg_ms", "kws_util_pct")


def _sanitize_diag(d) -> Optional[dict]:
    """过滤端侧上报的 diag 对象：只保留白名单内的有限数值（int/float，非 bool），最多 6 个键。"""
    if not isinstance(d, dict):
        return None
    out = {}
    for k in _DIAG_FIELDS:
        if k not in d:
            continue
        v = d[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv != fv or fv in (float("inf"), float("-inf")):
            continue
        out[k] = round(fv, 1)
    return out or None


class JsonlLogger:
    """按天滚动的 JSONL 日志 {dir}/YYYY-MM-DD.jsonl；写失败不影响服务。"""

    def __init__(self, directory: str = ""):
        self.dir = directory or ""
        self._warned = False
        if self.dir:
            try:
                os.makedirs(self.dir, exist_ok=True)
            except OSError:
                self.dir = ""

    def write(self, kind: str, **fields):
        rec = {"ts": _iso_now(), "kind": kind}
        rec.update(fields)
        if self.dir:
            path = os.path.join(self.dir, datetime.now().strftime("%Y-%m-%d") + ".jsonl")
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                if not self._warned:
                    self._warned = True
                    log.warning("jsonl 日志写入失败: %s", path)
        return rec


class Server:
    def __init__(self, cfg: dict, recognizer: Recognizer, nlu: Nlu, logger: Optional[JsonlLogger] = None):
        self.cfg = cfg
        sc = cfg.get("server") or {}
        self.host = str(sc.get("host", "0.0.0.0"))
        self.port = int(sc.get("port", 8765))
        self.health_port = int(sc.get("health_port", 8766))
        self.hb_s = float(sc.get("hb_s", 2.0))
        self.rx_timeout_s = float(sc.get("rx_timeout_s", 6.0))
        self.hello_timeout_s = float(sc.get("hello_timeout_s", 5.0))
        self.max_session_s = float(sc.get("max_session_s", 20.0))
        # v2 稳定性：写缓冲 drain 超时（秒）。客户端长时间不读（半开 / 卡死）→ 主动断开，防内存堆积
        self.drain_timeout_s = float(sc.get("drain_timeout_s", 5.0))

        self.devices = {}
        for d in cfg.get("devices") or []:
            sn = str(d.get("sn", "")).strip()
            tok = str(d.get("token", "")).strip()
            if sn and tok:
                self.devices[sn] = tok

        # L1 设备管理（注册表 + 管理 HTTP）；未启用时沿用 config.json 的静态白名单
        self.disabled: Set[str] = set()
        self.dev_meta: dict = {}
        ac = cfg.get("admin") or {}
        self.admin_enabled = bool(ac.get("enabled", False))
        self.admin_host = str(ac.get("host", self.host))
        self.admin_port = int(ac.get("port", 8767))
        self.admin_password = str(ac.get("password", "") or "")
        self._admin_srv: Optional[asyncio.AbstractServer] = None
        self.registry = None
        if self.admin_enabled:
            from .admin import DeviceRegistry, apply_registry

            self.registry = DeviceRegistry(str(ac.get("registry") or ""))
            self.registry.ensure_from_config(cfg.get("devices") or [])
            apply_registry(self)

        self.recognizer = recognizer
        self.nlu = nlu
        self.log_cfg = cfg.get("log") or {}
        self.logger = logger or JsonlLogger(self.log_cfg.get("dir", ""))
        self.vad_cfg = VadConfig(**(cfg.get("vad") or {}))

        self._tcp: Optional[asyncio.AbstractServer] = None
        self._http: Optional[asyncio.AbstractServer] = None
        self._conns: Set["Conn"] = set()
        self._started_at = time.monotonic()
        self._closing = False

    # ------------------------------------------------------------------ health
    def health(self) -> dict:
        ready = [c for c in self._conns if c.state == "ready"]
        active = [c for c in ready if c.session is not None and not c.session.closed]
        return {
            "ok": True,
            "server": P.SERVER_VERSION,
            "asr": self.recognizer.name,
            "two_pass": bool(self.recognizer.two_pass),
            "connected": len(ready),
            "sessions": len(active),
            "devices": sorted({c.device for c in ready if c.device}),
            "nlu": self.nlu.stats(),
            "uptime_s": int(time.monotonic() - self._started_at),
            "admin": bool(self._admin_srv is not None),
        }

    def kick(self, sn: str, code: str = "disabled", msg: str = "") -> int:
        """管理踢下线：给在线设备发 err{code} 后断开；返回被踢连接数。"""
        n = 0
        for c in list(self._conns):
            if c.state == "ready" and c.device == sn:
                c.send_json({"t": "err", "code": code, "msg": msg or code})
                c.close_now()
                n += 1
        if n:
            self.logger.write("admin_kick", device=sn, code=code, n=n)
        return n

    async def _handle_health(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=3.0)
            except Exception:  # noqa: BLE001
                data = b""
            first = data.split(b"\r\n", 1)[0].decode("latin1", "replace") if data else ""
            parts = first.split()
            if len(parts) >= 2 and parts[0] in ("GET", "HEAD") and parts[1].split("?")[0] == "/health":
                body = json.dumps(self.health(), ensure_ascii=False).encode("utf-8")
                head = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\nCache-Control: no-store\r\n\r\n"
                ).encode("ascii")
                writer.write(head + (b"" if parts[0] == "HEAD" else body))
            else:
                body = b'{"ok":false,"error":"not_found"}'
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
            try:
                await writer.drain()
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        self._tcp = await asyncio.start_server(self._handle, self.host, self.port, reuse_address=True)
        if self.health_port and self.health_port != self.port:
            self._http = await asyncio.start_server(self._handle_health, self.host, self.health_port, reuse_address=True)
        if self.admin_enabled and self.admin_password:
            from .admin import handle_http

            self._admin_srv = await asyncio.start_server(
                lambda r, w: handle_http(self, r, w), self.admin_host, self.admin_port, reuse_address=True)
            log.info("admin UI listening http://%s:%d/", self.admin_host, self.admin_port)
        elif self.admin_enabled:
            log.warning("admin.enabled=true 但 admin.password 为空：管理页未启动（请在 config.json 设置口令）")
        self._started_at = time.monotonic()
        log.info("NAS server %s listening tcp %s:%d (health :%d) asr=%s nlu=%s",
                 P.SERVER_VERSION, self.host, self.port, self.health_port, self.recognizer.name, self.nlu.stats())
        self.logger.write("server_start", host=self.host, port=self.port, health_port=self.health_port,
                          asr=self.recognizer.name, two_pass=bool(self.recognizer.two_pass), nlu=self.nlu.stats())

    async def serve_forever(self) -> None:
        if self._tcp is None:
            await self.start()
        await self._tcp.serve_forever()

    async def stop(self) -> None:
        if self._closing:
            return
        self._closing = True
        for c in list(self._conns):
            c.close_now()
        if self._conns:
            await asyncio.sleep(0.05)
        for srv in (self._tcp, self._http, self._admin_srv):
            if srv is None:
                continue
            srv.close()
            try:
                await srv.wait_closed()
            except Exception:  # noqa: BLE001
                pass
        self._tcp = None
        self._http = None
        self._admin_srv = None
        try:
            self.recognizer.close()
        except Exception:  # noqa: BLE001
            pass
        self.logger.write("server_stop")

    # ------------------------------------------------------------ connections
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            sock = writer.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except OSError:
                    pass
        except Exception:  # noqa: BLE001
            pass
        conn = Conn(self, reader, writer)
        self._conns.add(conn)
        await conn.run()

    def _maybe_save_audio(self, device: str, sess: Session) -> None:
        if not self.log_cfg.get("save_audio") or not sess.buf:
            return
        try:
            adir = self.log_cfg.get("audio_dir") or ""
            if not adir:
                return
            os.makedirs(adir, exist_ok=True)
            name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{device or 'unknown'}_s{sess.sid}.wav"
            path = os.path.join(adir, name)
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(P.PCM_SAMPLE_RATE)
                w.writeframes(bytes(sess.buf))
            self.logger.write("audio_saved", device=device, sid=sess.sid, path=path)
        except Exception as e:  # noqa: BLE001
            log.warning("保存会话音频失败: %s", e)


class Conn:
    """单条设备连接：NEW（待 hello）→ READY → CLOSED。"""

    def __init__(self, server: Server, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.srv = server
        self.reader = reader
        self.writer = writer
        peer = writer.get_extra_info("peername") or ("?", 0)
        self.peer_ip = str(peer[0]) if peer else "?"
        try:
            self.peer_port = int(peer[1])
        except (TypeError, IndexError, ValueError):
            self.peer_port = 0
        now = time.monotonic()
        self.connected_at_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        self.state = "new"   # new → ready
        self.device = ""
        self.app = ""
        self.t_connect = now
        self.last_rx = now
        self.hello_deadline = now + server.hello_timeout_s
        self.session: Optional[Session] = None
        self.last_final_sid: Optional[int] = None
        self.bad_state = 0
        self._last_ping_tx = 0.0
        self._watchdog: Optional[asyncio.Task] = None
        self._final_task: Optional[asyncio.Task] = None
        self._closed = False
        self._finished = False

    # ---------------------------------------------------------------- output
    def send_json(self, obj: dict) -> bool:
        if self._closed:
            return False
        try:
            self.writer.write(P.encode_json(obj))
            return True
        except Exception:  # noqa: BLE001
            self.close_now()
            return False

    async def fail(self, code: str, msg: str) -> None:
        """发 err 后断开（bad_state 除外）。"""
        self.send_json({"t": "err", "code": code, "msg": msg})
        try:
            await self.writer.drain()
        except Exception:  # noqa: BLE001
            pass
        self.srv.logger.write("err", device=self.device or None, ip=self.peer_ip, code=code, msg=msg)
        log.warning("err %s -> %s (%s) %s", code, self.peer_ip, self.device or "-", msg)
        self.close_now()

    def _bad_state(self, why: str) -> None:
        self.bad_state += 1
        self.srv.logger.write("bad_state", device=self.device or None, ip=self.peer_ip, why=why, n=self.bad_state)
        log.info("bad_state(%d) %s: %s", self.bad_state, self.peer_ip, why)
        self.send_json({"t": "err", "code": "bad_state", "msg": why})
        if self.bad_state >= 3:
            self.close_now()

    def close_now(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.writer.close()
        except Exception:  # noqa: BLE001
            pass

    async def _drain(self) -> bool:
        """带超时的写缓冲 flush（背压）：对端长时间不读 → 超时断开，避免服务端缓冲无限增长。"""
        if self._closed:
            return False
        try:
            await asyncio.wait_for(self.writer.drain(), timeout=self.srv.drain_timeout_s)
            return True
        except asyncio.TimeoutError:
            self.srv.logger.write("slow_client", device=self.device or None, ip=self.peer_ip,
                                  why="drain_timeout", timeout_s=self.srv.drain_timeout_s)
            log.warning("slow client %s (%s): drain > %.1fs, closing", self.peer_ip,
                        self.device or "-", self.srv.drain_timeout_s)
            self.close_now()
            return False
        except (ConnectionError, OSError):
            self.close_now()
            return False

    # ------------------------------------------------------------------ loop
    async def run(self) -> None:
        self._watchdog = asyncio.create_task(self._watch())
        why = "eof"
        try:
            while not self._closed:
                hdr = await self.reader.readexactly(4)
                length = P.decode_length(hdr)
                body = await self.reader.readexactly(length)
                if self._closed:
                    why = "closed"
                    break
                self.last_rx = time.monotonic()
                ftype, payload = body[0], body[1:]
                if ftype == P.TYPE_JSON:
                    try:
                        msg = P.decode_json(payload)
                    except P.ProtocolError as e:
                        await self.fail(e.code, e.msg)
                        why = e.code
                        break
                    try:
                        await self._on_json(msg)
                    except Exception:  # noqa: BLE001
                        log.exception("处理控制帧异常")
                        self.srv.logger.write("internal", device=self.device or None, detail="on_json")
                        await self.fail("internal", "internal error")
                        why = "internal"
                        break
                elif ftype == P.TYPE_PCM:
                    try:
                        await self._on_pcm(payload)
                    except Exception:  # noqa: BLE001
                        log.exception("处理音频帧异常")
                        self.srv.logger.write("internal", device=self.device or None, detail="on_pcm")
                        await self.fail("internal", "internal error")
                        why = "internal"
                        break
                else:
                    self.srv.logger.write("frame_unknown_type", device=self.device or None, ftype=ftype, nbytes=len(payload))
                # 让出事件循环：客户端一次突发多帧时不饿死心跳 / 其他连接 / 后台结论任务
                await asyncio.sleep(0)
        except asyncio.IncompleteReadError:
            why = "eof"
        except P.ProtocolError as e:
            await self.fail(e.code, e.msg)
            why = e.code
        except (ConnectionError, OSError):
            why = "conn_error"
        except asyncio.CancelledError:
            why = "cancelled"
            raise
        finally:
            self._finish(why)

    def _finish(self, why: str) -> None:
        if self._finished:
            return
        self._finished = True
        self._closed = True
        wd, self._watchdog = self._watchdog, None
        if wd is not None and wd is not asyncio.current_task():
            wd.cancel()
        task, self._final_task = self._final_task, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        if self.session is not None and not self.session.closed:
            sid = self.session.sid
            self.session.abort()
            self.srv.logger.write("session_abort", device=self.device or None, sid=sid, why=why)
        self.session = None
        try:
            self.writer.close()
        except Exception:  # noqa: BLE001
            pass
        self.srv._conns.discard(self)
        if self.device:
            self.srv.logger.write("close", device=self.device, why=why)

    async def _watch(self) -> None:
        srv = self.srv
        try:
            while not self._closed:
                await asyncio.sleep(0.2)
                now = time.monotonic()
                if self.state == "new" and now >= self.hello_deadline:
                    self.srv.logger.write("close", device=None, ip=self.peer_ip, why="hello_timeout")
                    self.close_now()
                    break
                if now - self.last_rx > srv.rx_timeout_s:
                    self.srv.logger.write("close", device=self.device or None, ip=self.peer_ip, why="rx_timeout")
                    self.close_now()
                    break
                if self.state == "ready" and now - self._last_ping_tx >= srv.hb_s:
                    self._last_ping_tx = now
                    self.send_json({"t": "ping", "ts": int(now * 1000) % 0xFFFFFFFF})
                s = self.session
                if s is not None and not s.closed and not s.concluded and now >= s.deadline:
                    if s.begin_end("deadline"):
                        self._schedule_final(s)
                    self.srv.logger.write("session_deadline", device=self.device, sid=s.sid, concluded=True)
                if not await self._drain():
                    break
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------- dispatch
    async def _on_json(self, msg: dict) -> None:
        t = msg.get("t")
        if self.state == "new":
            if t == "hello":
                await self._on_hello(msg)
            else:
                self._bad_state(f"expect hello first, got {t!r}")
            return
        if t == "ping":
            # v0.4：ping 可顺带上报端侧诊断（麦克风电平/丢帧/KWS 耗时），存到 dev_meta 供管理页展示
            if "diag" in msg:
                self._store_diag(msg.get("diag"))
            self.send_json({"t": "pong", "ts": msg.get("ts")})
        elif t == "pong":
            pass
        elif t == "hello":
            self._bad_state("duplicate hello")
        elif t == "wake":
            await self._on_wake(msg)
        elif t == "end":
            self._on_end(msg)
        elif t == "ack":
            self._on_ack(msg)
        else:
            # 未知 t：向前兼容，忽略并记日志
            self.srv.logger.write("msg_unknown", device=self.device, t=str(t))

    async def _on_hello(self, msg: dict) -> None:
        proto = msg.get("proto")
        if proto != P.PROTO_VERSION or isinstance(proto, bool):
            await self.fail("bad_proto", f"proto {proto!r} not supported (want {P.PROTO_VERSION})")
            return
        device = str(msg.get("device", ""))
        token = str(msg.get("token", ""))
        if device in self.srv.disabled:
            await self.fail("disabled", "device disabled by admin")
            return
        want = self.srv.devices.get(device)
        ok = bool(want) and len(token) == len(want) and hmac.compare_digest(token, want)
        if not ok:
            await self.fail("bad_token", "device not registered or token mismatch")
            return
        self.device = device
        self.app = str(msg.get("app", ""))
        self.state = "ready"
        meta = self.srv.dev_meta.setdefault(device, {})
        meta["last_seen"] = _iso_now()
        meta["last_ip"] = self.peer_ip
        meta["last_app"] = self.app
        # v0.4：hello 可带端侧诊断 diag（麦克风电平/丢帧/KWS 耗时等）
        if "diag" in msg:
            self._store_diag(msg.get("diag"))
        self._last_ping_tx = time.monotonic()
        self.send_json({
            "t": "hello_ok", "proto": P.PROTO_VERSION, "server": P.SERVER_VERSION,
            "asr": self.srv.recognizer.name, "hb": _hb_value(self.srv.hb_s),
            "two_pass": bool(self.srv.recognizer.two_pass),
        })
        log.info("hello ok: device=%s app=%s ip=%s", device, self.app, self.peer_ip)
        self.srv.logger.write("hello", device=device, ip=self.peer_ip, app=self.app)

    def _store_diag(self, diag) -> None:
        """v0.4：保存端侧诊断到 dev_meta（白名单过滤；非 dict / 空对象忽略）。"""
        clean = _sanitize_diag(diag)
        if not clean or not self.device:
            return
        meta = self.srv.dev_meta.setdefault(self.device, {})
        meta["diag"] = clean
        meta["diag_ts"] = _iso_now()
        meta["last_seen"] = _iso_now()

    async def _on_wake(self, msg: dict) -> None:
        sid = msg.get("sid")
        if not isinstance(sid, int) or isinstance(sid, bool) or not (0 <= sid <= 0xFFFFFFFF):
            self._bad_state("wake: invalid sid")
            return
        src = str(msg.get("src", "kws"))[:16]
        interrupt = bool(msg.get("interrupt", False))
        # v0.4 oneshot：ww{start,end} = 唤醒词在本次会话音频流里的起止采样索引（16 kHz，相对流首样本）。
        # 客户端从唤醒词起点开始推流，服务端丢弃流最前面的 (end - start) 个采样（唤醒词段）。
        ww_out = None
        trim = 0
        ww = msg.get("ww")
        if isinstance(ww, dict):
            st_v, en_v = ww.get("start"), ww.get("end")
            if (isinstance(st_v, int) and not isinstance(st_v, bool)
                    and isinstance(en_v, int) and not isinstance(en_v, bool)
                    and st_v >= 0 and en_v > st_v):
                trim = min(en_v - st_v, MAX_WAKE_TRIM_SAMPLES)
                ww_out = {"start": st_v, "end": en_v}
        if self.session is not None and not self.session.closed:
            self.srv.logger.write("session_replaced", device=self.device, old_sid=self.session.sid, new_sid=sid)
            self._cancel_final()
            self.session.abort()
        cfg = SessionConfig(max_session_s=self.srv.max_session_s, vad=self.srv.vad_cfg)
        self.session = Session(sid, src, self.srv.recognizer, self.srv.nlu, cfg, wake_trim=trim)
        self.srv.logger.write("session_start", device=self.device, sid=sid, src=src,
                              interrupt=interrupt, ww=ww_out, trim_samples=trim)
        # v0.4：收到 wake 立即回一帧 partial{wake:true} 作为预反馈（端侧可立即白闪/预亮，不必等 sp）
        if self.send_json({"t": "partial", "sid": sid, "wake": True}):
            await self._drain()

    async def _on_pcm(self, payload: bytes) -> None:
        s = self.session
        if s is None or s.closed or s.concluded:
            return  # 无活动会话 / 已 end / 已判端点：丢弃，不计 bad_state（容忍尾帧）
        if len(payload) == 0 or (len(payload) & 1):
            self.srv.logger.write("pcm_drop", device=self.device, sid=s.sid, nbytes=len(payload), why="empty_or_odd")
            return
        if len(payload) > P.PCM_MAX_FRAME_BYTES:
            self.srv.logger.write("pcm_drop", device=self.device, sid=s.sid, nbytes=len(payload), why="too_large")
            return
        msgs = s.feed_pcm(payload)
        if msgs:
            # 先写并 flush：端点 partial{ep} 必须赶在重识别开始前真正离开服务端
            await self._emit(msgs, s)
        if s.pending_final and not self._closed:
            self._schedule_final(s)

    def _on_end(self, msg: dict) -> None:
        sid = msg.get("sid")
        reason = str(msg.get("reason", "timeout"))
        s = self.session
        if s is None or s.closed:
            if self.last_final_sid is not None and sid == self.last_final_sid:
                return  # 结论后的收尾 end：静默接受
            self._bad_state("end without active session")
            return
        if sid != s.sid:
            self._bad_state("end: sid mismatch")
            return
        if reason == "cancel":
            # 用户取消：无论结论是否已在生成，直接丢弃（在途的重识别结果作废）
            self._cancel_final()
            s.abort()
            self.srv.logger.write("session_end", device=self.device, sid=s.sid, reason="cancel",
                                  audio_ms=int(s.audio_ms), peak_db=round(s.vad.peak_db, 1))
            self.session = None
            return
        if s.concluded:
            return  # 端点已判、final 正在后台生成：忽略这次 end，final 照常下发
        if s.begin_end(reason):
            self._schedule_final(s)

    def _schedule_final(self, s: Session) -> None:
        t = self._final_task
        if t is not None and not t.done():
            return
        self._final_task = asyncio.create_task(self._conclude(s))

    def _cancel_final(self) -> None:
        t, self._final_task = self._final_task, None
        if t is not None and not t.done():
            t.cancel()

    async def _conclude(self, s: Session) -> None:
        """后台结论：finish + 第二遍重识别 + NLU 放线程池跑，事件循环全程可用（心跳 / 其他连接）。"""
        try:
            msgs = await asyncio.to_thread(s.build_final)
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001 - 极端兜底：重活异常不拖垮连接，也必须给端侧一个结论
            log.exception("生成结论异常")
            self.srv.logger.write("internal", device=self.device or None, detail="conclude")
            msgs = s.fail_final()
        if self._closed or self.session is not s:
            return  # 结论期间连接已断 / 会话被顶替 / 已取消
        if msgs:
            await self._emit(msgs, s)
        self.srv.logger.write("session_end", device=self.device, sid=s.sid, reason=s.end_reason or "final",
                              audio_ms=int(s.audio_ms), peak_db=round(s.vad.peak_db, 1))
        if self.session is s:
            self.session = None

    def _on_ack(self, msg: dict) -> None:
        sid = msg.get("sid")
        s = self.session
        valid = (s is not None and s.sid == sid) or (self.last_final_sid is not None and sid == self.last_final_sid)
        if not valid:
            self._bad_state("ack: unknown sid")
            return
        self.srv.logger.write("ack", device=self.device, sid=sid, cmd=msg.get("cmd"),
                              ok=bool(msg.get("ok")), err=str(msg.get("err", "")))

    async def _emit(self, msgs: List[dict], sess: Session) -> bool:
        sent = True
        for m in msgs:
            if not self.send_json(m):
                sent = False
                break
            t = m.get("t")
            if t in ("final", "nomatch"):
                self.last_final_sid = m.get("sid")
                self.srv.logger.write(
                    "result", device=self.device, sid=m.get("sid"), t=t, text=m.get("text", ""),
                    cmd=m.get("cmd"), dsl=m.get("dsl"), risk=m.get("risk"), match=m.get("match"),
                    score=m.get("score"), reason=m.get("reason"), lat=m.get("lat"),
                    two_pass=bool(sess.recognizer.two_pass), rescore_used=bool(sess.rescore_used),
                    audio_ms=int(sess.audio_ms), peak_db=round(sess.vad.peak_db, 1),
                    voiced_ms=int(sess.vad.voiced_ms),
                )
                meta = self.srv.dev_meta.setdefault(self.device, {})
                meta["last_seen"] = _iso_now()
                meta["last_result"] = {"ts": _iso_now(), "t": t, "text": m.get("text", ""),
                                       "cmd": m.get("cmd"), "match": m.get("match"),
                                       "lat": m.get("lat")}
                self.srv._maybe_save_audio(self.device, sess)
        if sent and not self._closed:
            sent = await self._drain()
        return sent
