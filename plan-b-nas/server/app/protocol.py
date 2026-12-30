"""方案 B 协议 v1 帧编解码（与 plan-b-nas/protocol/protocol-v1.md 对应）。

帧格式：uint32 length(BE) | uint8 type | payload(length - 1 bytes)
  length   = 1 + len(payload)，合法范围 2..65535
  type     = 0x01 JSON 控制帧（UTF-8 对象）；0x02 PCM 音频帧（s16le / 16 kHz / mono）
本模块只做纯编解码与常量，不做 IO。
"""
from __future__ import annotations

import json
import struct
from typing import Any, Dict, List, Optional, Tuple

TYPE_JSON = 0x01
TYPE_PCM = 0x02

PROTO_VERSION = 1
SERVER_VERSION = "b0.4"

MIN_FRAME = 2          # 1 字节 type + 至少 1 字节 payload
MAX_FRAME = 65535
PCM_SAMPLE_RATE = 16000
PCM_FRAME_BYTES = 1280     # 40 ms
PCM_MAX_FRAME_BYTES = 3200  # 100 ms（协议允许上限）


class ProtocolError(Exception):
    """帧/JSON 层错误：code 对应协议 err.code（当前只产生 bad_frame）。"""

    def __init__(self, code: str, msg: str):
        super().__init__(f"{code}: {msg}")
        self.code = code
        self.msg = msg


def encode_frame(ftype: int, payload: bytes) -> bytes:
    if not 0 <= ftype <= 0xFF:
        raise ValueError(f"bad frame type: {ftype}")
    length = 1 + len(payload)
    if length < MIN_FRAME or length > MAX_FRAME:
        raise ValueError(f"frame too large: payload {len(payload)} bytes (max {MAX_FRAME - 1})")
    return struct.pack(">IB", length, ftype) + payload


def encode_json(obj: Dict[str, Any]) -> bytes:
    payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return encode_frame(TYPE_JSON, payload)


def encode_pcm(pcm: bytes) -> bytes:
    return encode_frame(TYPE_PCM, bytes(pcm))


def decode_length(hdr4: bytes) -> int:
    """解析 4 字节长度头（含 type 字节），非法抛 ProtocolError('bad_frame')。"""
    if len(hdr4) != 4:
        raise ProtocolError("bad_frame", "short header")
    (length,) = struct.unpack(">I", hdr4)
    if length < MIN_FRAME or length > MAX_FRAME:
        raise ProtocolError("bad_frame", f"length {length} out of range [{MIN_FRAME},{MAX_FRAME}]")
    return length


def decode_json(payload: bytes) -> Dict[str, Any]:
    try:
        obj = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError("bad_frame", f"bad json: {e}") from e
    if not isinstance(obj, dict):
        raise ProtocolError("bad_frame", "json payload is not an object")
    return obj


class FrameBuffer:
    """流式解帧缓冲（主要用于单测与脚本客户端）。feed(data) 返回完整帧列表 [(type, payload), ...]。"""

    def __init__(self) -> None:
        self.buf = bytearray()

    def feed(self, data: bytes) -> List[Tuple[int, bytes]]:
        self.buf.extend(data)
        out: List[Tuple[int, bytes]] = []
        while len(self.buf) >= 4:
            length = decode_length(bytes(self.buf[:4]))
            total = 4 + length
            if len(self.buf) < total:
                break
            ftype = self.buf[4]
            payload = bytes(self.buf[5:total])
            del self.buf[:total]
            out.append((ftype, payload))
        return out

    def pending(self) -> int:
        return len(self.buf)


def pcm_duration_ms(pcm: bytes, sample_rate: int = PCM_SAMPLE_RATE) -> float:
    return (len(pcm) // 2) * 1000.0 / sample_rate


def make_tone_pcm(ms: int, freq: float = 440.0, amp: float = 0.25, sample_rate: int = PCM_SAMPLE_RATE) -> bytes:
    """生成用于链路自测的正弦测试 PCM（s16le / 16 kHz / mono）。"""
    import math

    n = int(sample_rate * ms / 1000)
    scale = 32767.0 * amp
    data = bytearray()
    for i in range(n):
        v = int(scale * math.sin(2.0 * math.pi * freq * i / sample_rate))
        data += struct.pack("<h", v)
    return bytes(data)


def make_silence_pcm(ms: int, sample_rate: int = PCM_SAMPLE_RATE) -> bytes:
    return b"\x00\x00" * int(sample_rate * ms / 1000)


def iter_pcm_frames(pcm: bytes, frame_bytes: int = PCM_FRAME_BYTES) -> List[bytes]:
    """把整段 PCM 切成 40 ms 帧（末尾不足一帧的原样返回，偶数字节）。"""
    out = []
    for i in range(0, len(pcm), frame_bytes):
        chunk = pcm[i:i + frame_bytes]
        if len(chunk) % 2:
            chunk = chunk[:-1]
        if chunk:
            out.append(chunk)
    return out
