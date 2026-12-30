"""能量端点检测（尾静音判定）。

- 逐帧计算 RMS dBFS（相对 16-bit 满幅 32768）；
- dBFS ≥ speech_db 的帧计为「有声」，累计达到 min_speech_ms 后进入「已开口」状态；
- 已开口后连续静音达到 silence_ms（默认 300 ms）即判定端点；
- 不做噪声自适应（配置固定阈值即可；后续可换 Silero / TEN-VAD，接口不变）。
"""
from __future__ import annotations

import math
import sys
from array import array
from dataclasses import dataclass


def pcm_dbfs(pcm: bytes) -> float:
    """16-bit little-endian mono PCM 的 RMS 电平（dBFS）。空帧返回 -120。"""
    n = len(pcm) // 2
    if n <= 0:
        return -120.0
    a = array("h")
    a.frombytes(pcm[: n * 2])
    if sys.byteorder == "big":
        a.byteswap()
    s = 0
    for x in a:
        s += x * x
    rms = math.sqrt(s / n) / 32768.0
    return 20.0 * math.log10(rms + 1e-12)


@dataclass
class VadConfig:
    speech_db: float = -40.0
    min_speech_ms: float = 120.0
    silence_ms: float = 300.0
    sample_rate: int = 16000
    # 自适应提前端点：流式文本已是「精确唯一且非其他说法前缀」的命令说法时，
    # 尾静音只需 early_silence_ms 即可收尾（把等待时间提前反馈给用户，省 ~140 ms）
    early_enabled: bool = True
    early_silence_ms: float = 160.0


class EnergyEndpointer:
    def __init__(self, cfg: VadConfig | None = None):
        self.cfg = cfg or VadConfig()
        self.reset()

    def reset(self) -> None:
        self.db = -120.0
        self.voiced_ms = 0.0
        self.silence_ms = 0.0
        self.saw_speech = False
        self.frames = 0
        self.peak_db = -120.0

    def feed(self, pcm: bytes) -> bool:
        """喂一帧 PCM，返回是否检测到端点。"""
        self.frames += 1
        self.db = pcm_dbfs(pcm)
        if self.db > self.peak_db:
            self.peak_db = self.db
        dur_ms = (len(pcm) // 2) * 1000.0 / self.cfg.sample_rate
        if self.db >= self.cfg.speech_db:
            self.silence_ms = 0.0
            self.voiced_ms += dur_ms
            if self.voiced_ms >= self.cfg.min_speech_ms:
                self.saw_speech = True
        elif self.saw_speech:
            self.silence_ms += dur_ms
        return self.saw_speech and self.silence_ms >= self.cfg.silence_ms

    @property
    def has_speech(self) -> bool:
        return self.saw_speech
