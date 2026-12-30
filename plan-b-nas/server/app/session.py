"""方案 B 会话状态机（每条连接同一时刻只有一个活动会话）。

生命周期（v2 两阶段结论）：
  wake → STREAMING（feed_pcm 逐帧：能量端点 + 流式 ASR partial）
       → 端点（VAD / 自适应提前端点）：feed_pcm 立即返回 partial{ep:true}（端侧即时反馈）；
         重活（流式收尾 finish + 第二遍识别 + NLU）留给 build_final()，由 net 层放到工作线程，
         既不阻塞事件循环（心跳 / 其他连接），也不会把 ep 反馈拖到重识别之后才发出
       → 端侧 end(reason)：cancel 直接丢弃；其余未结论则 begin_end() → build_final()
       → 20 s 上限：同 end 冲刷
  concluded / pending_final / closed 之后，后续音频帧一律忽略。
v0.4 oneshot：wake 可带 ww{start,end}（16 kHz 采样索引，相对本次会话音频流首样本）；服务端把流最前面
  (end - start) 个采样（唤醒词段）丢弃，不送 VAD/ASR/两遍缓存，使「唤醒词 + 命令」连说时 ASR 只看到命令。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional

from .asr import AsrStream, Recognizer
from .nlu import Nlu, NluResult
from .protocol import PCM_SAMPLE_RATE
from .vad import EnergyEndpointer, VadConfig

MAX_AUDIO_BYTES = 20 * PCM_SAMPLE_RATE * 2  # 20 s 上限的音频缓存（两遍识别用）
MAX_WAKE_TRIM_SAMPLES = 10 * PCM_SAMPLE_RATE  # 唤醒词段最多丢弃 10 s（防异常 ww 把整段会话吃掉）


@dataclass
class SessionConfig:
    max_session_s: float = 20.0
    vad: VadConfig = field(default_factory=VadConfig)


class Session:
    def __init__(
        self,
        sid: int,
        src: str,
        recognizer: Recognizer,
        nlu: Nlu,
        cfg: SessionConfig | None = None,
        now: Optional[float] = None,
        wake_trim: int = 0,
    ):
        self.sid = int(sid)
        self.src = str(src or "kws")
        self.recognizer = recognizer
        self.nlu = nlu
        self.cfg = cfg or SessionConfig()
        # v0.4 oneshot：开头要丢弃的唤醒词采样数（剩余待丢数 / 初始总数）
        self.wake_trim = max(0, min(int(wake_trim or 0), MAX_WAKE_TRIM_SAMPLES))
        self.wake_trim_total = self.wake_trim
        self.t0 = time.monotonic() if now is None else float(now)
        self.deadline = self.t0 + self.cfg.max_session_s
        self.vad = EnergyEndpointer(self.cfg.vad)
        self.stream: AsrStream = recognizer.open()
        self.buf = bytearray()
        self.audio_ms = 0.0
        self.partial_text = ""
        self.endpoint_ms: Optional[float] = None
        self.concluded = False       # 已判结论（不再收音频 / 不再改判定）
        self.pending_final = False   # 已判结论但 final/nomatch 尚未生成（build_final 待跑 / 在跑）
        self.closed = False
        self.end_reason = ""         # endpoint / timeout / max / deadline
        self.result: Optional[NluResult] = None
        self.final_text = ""
        self.final_msg: Optional[dict] = None
        self.rescore_used = False

    # ------------------------------------------------------------------ helpers
    def _partial(self, text: str, ep: bool = False, sp: bool = False) -> dict:
        m = {"t": "partial", "sid": self.sid, "text": text}
        if ep:
            m["ep"] = True
        if sp:
            m["sp"] = True
        return m

    def _close_stream(self) -> None:
        try:
            self.stream.close()
        except Exception:  # noqa: BLE001
            pass

    def abort(self) -> None:
        """直接丢弃（新 wake 顶替 / cancel / 连接断开）：不发任何结论。"""
        self.closed = True
        self.concluded = True
        self.pending_final = False
        self._close_stream()

    # --------------------------------------------------------------------- feed
    def feed_pcm(self, pcm: bytes, now: Optional[float] = None) -> List[dict]:
        """喂一帧 PCM（偶数字节），返回要立即下发的消息（partial / partial{ep}）。

        端点命中时只做「标记 + 返回 partial{ep:true}」，重活由 build_final() 完成；
        调用方（net 层）应先把本返回值 flush 出去，再异步调度 build_final()。
        """
        if self.closed or self.concluded or not pcm:
            return []
        # v0.4 oneshot：先丢掉流开头的唤醒词段（不计数、不进 VAD/ASR/buf）
        if self.wake_trim > 0:
            drop = min(self.wake_trim, len(pcm) // 2)
            if drop > 0:
                pcm = pcm[drop * 2:]
                self.wake_trim -= drop
            if not pcm:
                return []
        if len(self.buf) + len(pcm) <= MAX_AUDIO_BYTES:
            self.buf.extend(pcm)
        self.audio_ms += (len(pcm) // 2) * 1000.0 / PCM_SAMPLE_RATE

        had_speech = self.vad.has_speech
        endpoint = self.vad.feed(pcm)

        try:
            text = (self.stream.feed(pcm) or "").strip()
        except Exception:  # noqa: BLE001 - 单帧识别异常不终止会话
            text = self.partial_text

        out: List[dict] = []
        if (not had_speech) and self.vad.has_speech:
            # 开口反馈：端侧收到后立即给一个轻量的「在听/听到了」反馈，不必等识别结果
            out.append(self._partial("", sp=True))

        if not endpoint and self.vad.has_speech:
            ev = self.cfg.vad
            if (getattr(ev, "early_enabled", False)
                    and self.vad.silence_ms >= ev.early_silence_ms
                    and text and self.nlu.can_early_end(text)):
                endpoint = True

        if endpoint:
            return out + self.begin_endpoint()

        if text and text != self.partial_text:
            self.partial_text = text
            out.append(self._partial(text))
        return out

    def begin_endpoint(self) -> List[dict]:
        """端点帧：标记结论并立即返回 partial{ep:true}；重活留给 build_final()。"""
        if self.closed or self.concluded:
            return []
        self.endpoint_ms = self.vad.silence_ms
        self.concluded = True
        self.pending_final = True
        self.end_reason = "endpoint"
        # 关键：立即给出「已说完、正在处理」信号，且用当前流式文本，不等 finish / 第二遍
        return [self._partial(self.partial_text, ep=True)]

    def begin_end(self, reason: str) -> bool:
        """端侧 end / 20 s 上限：标记结论，由调用方随后调度 build_final()。cancel 直接走 abort()。"""
        if self.closed or self.concluded:
            return False
        self.concluded = True
        self.pending_final = True
        self.end_reason = str(reason or "timeout")
        return True

    # ----------------------------------------------------------------- finalize
    def build_final(self, now: Optional[float] = None) -> List[dict]:
        """重活（在 net 层的工作线程里调用）：流式收尾 + 第二遍识别 + NLU → [final] / [nomatch]。"""
        if not self.pending_final:
            return []

        try:
            text1 = (self.stream.finish() or "").strip()
        except Exception:  # noqa: BLE001
            text1 = self.partial_text

        t_asr0 = time.monotonic()
        text = text1
        if self.recognizer.two_pass:
            try:
                t2 = self.recognizer.rescore(bytes(self.buf))
            except Exception:  # noqa: BLE001 - 第二遍失败回退第一遍
                t2 = None
            if t2 and t2.strip():
                text = t2.strip()
                self.rescore_used = True
        asr_ms = int(round((time.monotonic() - t_asr0) * 1000))

        t_nlu0 = time.monotonic()
        try:
            res = self.nlu.match(text)
        except Exception:  # noqa: BLE001
            res = None
        nlu_ms = max(0, int(round((time.monotonic() - t_nlu0) * 1000)))

        ep_ms = int(round(self.endpoint_ms)) if self.endpoint_ms is not None else 0
        # total：从「说完话」到 final 的近似服务端耗时 = 尾静音等待 + 第二遍识别 + NLU
        lat = {"ep": ep_ms, "asr": asr_ms, "nlu": nlu_ms, "total": ep_ms + asr_ms + nlu_ms}

        self.final_text = text
        self.result = res
        if res is not None:
            msg = {
                "t": "final", "sid": self.sid, "text": text,
                "cmd": res.cmd, "dsl": list(res.actions), "risk": res.risk,
                "score": res.score, "match": res.match, "lat": lat,
            }
        else:
            reason = "no_rule" if text.strip() else "no_speech"
            msg = {"t": "nomatch", "sid": self.sid, "text": text, "reason": reason, "lat": lat}

        self.final_msg = msg
        self.pending_final = False
        self.closed = True
        self._close_stream()
        return [msg]

    def fail_final(self) -> List[dict]:
        """极端异常兜底：build_final 抛出未预期异常时仍给出 nomatch，端侧不会无限等待。"""
        self.pending_final = False
        self.closed = True
        self._close_stream()
        ep_ms = int(round(self.endpoint_ms)) if self.endpoint_ms is not None else 0
        msg = {"t": "nomatch", "sid": self.sid, "text": "", "reason": "no_speech",
               "lat": {"ep": ep_ms, "asr": 0, "nlu": 0, "total": ep_ms}}
        self.final_msg = msg
        return [msg]

    # ------------------------------------------------------------------ summary
    def summary(self) -> dict:
        return {
            "sid": self.sid, "src": self.src, "audio_ms": int(self.audio_ms),
            "peak_db": round(self.vad.peak_db, 1), "voiced_ms": int(self.vad.voiced_ms),
            "endpoint_ms": None if self.endpoint_ms is None else int(self.endpoint_ms),
            "wake_trim_samples": self.wake_trim_total,
        }
