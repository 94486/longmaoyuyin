"""ASR 适配层（方案 B 独立选型；不对 A 的模型/参数做任何假设）。

- 接口：Recognizer.open() → AsrStream（feed(pcm_bytes)→当前文本；finish()→整句文本）；
          Recognizer.rescore(pcm_bytes) → 第二遍离线识别文本（未启用时返回 None）。
- 内置实现：
  * MockRecognizer          无模型，按音频时长逐字吐字（协议/链路/单测用）
  * SherpaStreamingRecognizer  sherpa-onnx 流式 zipformer（transducer，int8）
  * SherpaOfflineRescorer       sherpa-onnx 离线 sense_voice / paraformer（两遍识别的第二遍）
- 两遍识别：第一遍流式出 partial；端点后由 Session 先发 partial{ep:true} 让端侧即时反馈，
  再调用 rescore() 对整段音频重识别得到更准的 final 文本；rescore 失败/为空时回退第一遍结果。
"""
from __future__ import annotations

import glob
import os
from typing import Optional


class AsrStream:
    def feed(self, pcm: bytes) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def finish(self) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass


class Recognizer:
    name = "base"

    def open(self) -> AsrStream:  # pragma: no cover - interface
        raise NotImplementedError

    @property
    def two_pass(self) -> bool:
        return False

    def rescore(self, pcm: bytes) -> Optional[str]:
        return None

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- mock
class _MockStream(AsrStream):
    """仅在有声（dBFS ≥ gate_db）的音频上累计时长并逐字吐字；纯静音不产生文本（模拟真实 ASR）。"""

    def __init__(self, text: str, char_ms: float, gate_db: float = -45.0):
        from .vad import pcm_dbfs

        self._dbfs = pcm_dbfs
        self.text = text
        self.char_ms = max(1.0, float(char_ms))
        self.gate_db = float(gate_db)
        self.audio_ms = 0.0

    def _revealed(self) -> str:
        if not self.text:
            return ""
        k = int(self.audio_ms // self.char_ms)
        return self.text[: max(0, min(len(self.text), k))]

    def feed(self, pcm: bytes) -> str:
        if pcm and self._dbfs(pcm) >= self.gate_db:
            self.audio_ms += (len(pcm) // 2) * 1000.0 / 16000.0
        return self._revealed()

    def finish(self) -> str:
        return self._revealed()


class MockRecognizer(Recognizer):
    """测试用：把有声时长映射为固定文本的逐字吐字；可选 rescore_text 模拟两遍识别。"""

    def __init__(self, text: str = "息屏", char_ms: float = 200.0, rescore_text: Optional[str] = None,
                 gate_db: float = -45.0):
        self.text = text or ""
        self.char_ms = float(char_ms)
        self.rescore_text = rescore_text
        self.gate_db = float(gate_db)

    @property
    def name(self) -> str:  # type: ignore[override]
        return "mock+rescore" if self.rescore_text is not None else "mock"

    @property
    def two_pass(self) -> bool:
        return self.rescore_text is not None

    def open(self) -> AsrStream:
        return _MockStream(self.text, self.char_ms, self.gate_db)

    def rescore(self, pcm: bytes) -> Optional[str]:
        if self.rescore_text is None:
            return None
        from .vad import pcm_dbfs

        # 整段里至少有一帧有声才出文本（纯静音 → 空）
        if len(pcm) < 2:
            return ""
        voiced = False
        for i in range(0, len(pcm), 1280):
            if pcm_dbfs(pcm[i:i + 1280]) >= -45.0:
                voiced = True
                break
        return self.rescore_text if voiced else ""


# -------------------------------------------------------------------- sherpa-onnx
def _pick_file(model_dir: str, patterns, prefer: str = "int8") -> str:
    """在 model_dir 里按 glob 模式找模型文件；多个候选中优先文件名含 prefer（默认 int8）的。"""
    cands = []
    for pat in patterns:
        cands.extend(glob.glob(os.path.join(model_dir, pat)))
    cands = sorted({c for c in cands if os.path.isfile(c)})
    if not cands:
        raise FileNotFoundError(f"在 {model_dir} 找不到 {patterns} 匹配的文件")
    if prefer:
        for c in cands:
            if prefer in os.path.basename(c):
                return c
    return cands[0]


class _SherpaStream(AsrStream):
    def __init__(self, owner: "SherpaStreamingRecognizer"):
        self.owner = owner
        self.s = owner.rec.create_stream()
        self._text = ""

    def _decode(self) -> str:
        rec = self.owner.rec
        s = self.s
        while rec.is_ready(s):
            rec.decode_stream(s)
        r = rec.get_result(s)
        if not isinstance(r, str):
            r = getattr(r, "text", str(r))
        return (r or "").strip()

    def feed(self, pcm: bytes) -> str:
        if not pcm:
            return self._text
        np = self.owner.np
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        self.s.accept_waveform(self.owner.sample_rate, x)
        self._text = self._decode()
        return self._text

    def finish(self) -> str:
        np = self.owner.np
        try:
            tail = np.zeros(int(self.owner.sample_rate * 0.4), dtype=np.float32)
            self.s.accept_waveform(self.owner.sample_rate, tail)
            self.s.input_finished()
            self._text = self._decode()
        except Exception:  # noqa: BLE001 - 收尾失败时保留最后一次 partial 文本
            pass
        return self._text


class SherpaStreamingRecognizer(Recognizer):
    """sherpa-onnx 流式 zipformer（transducer, int8）。模型目录需含 tokens.txt 与 encoder/decoder/joiner onnx。"""

    def __init__(
        self,
        model_dir: str,
        num_threads: int = 2,
        decoding_method: str = "greedy_search",
        provider: str = "cpu",
        sample_rate: int = 16000,
        rescorer: Optional["SherpaOfflineRescorer"] = None,
    ):
        try:
            import numpy as np  # noqa: F401
            import sherpa_onnx
        except ImportError as e:  # pragma: no cover - 环境缺依赖时给出明确提示
            raise RuntimeError("需要 sherpa-onnx 与 numpy：pip install -r requirements.txt") from e
        if not os.path.isdir(model_dir):
            raise FileNotFoundError(f"ASR 模型目录不存在: {model_dir}")
        self.np = np
        self.sample_rate = int(sample_rate)
        self.model_dir = model_dir
        tokens = _pick_file(model_dir, ["tokens.txt"], prefer="")
        encoder = _pick_file(model_dir, ["encoder*.onnx"])
        decoder = _pick_file(model_dir, ["decoder*.onnx"])
        joiner = _pick_file(model_dir, ["joiner*.onnx"])
        self.rec = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=tokens,
            encoder=encoder,
            decoder=decoder,
            joiner=joiner,
            num_threads=int(num_threads),
            sample_rate=self.sample_rate,
            feature_dim=80,
            decoding_method=str(decoding_method),
            enable_endpoint_detection=False,
            provider=str(provider),
        )
        self.rescorer = rescorer

    def set_rescorer(self, rescorer: "SherpaOfflineRescorer") -> None:
        self.rescorer = rescorer

    @property
    def two_pass(self) -> bool:
        return self.rescorer is not None

    @property
    def name(self) -> str:  # type: ignore[override]
        base = f"streaming-zipformer:{os.path.basename(os.path.normpath(self.model_dir))}"
        return base + (f"+{self.rescorer.name}" if self.rescorer is not None else "")

    def open(self) -> AsrStream:
        return _SherpaStream(self)

    def rescore(self, pcm: bytes) -> Optional[str]:
        if self.rescorer is None:
            return None
        try:
            return self.rescorer.transcribe(pcm, self.sample_rate)
        except Exception:  # noqa: BLE001 - 第二遍失败回退第一遍
            return None


class SherpaOfflineRescorer:
    """离线第二遍识别：sense_voice（默认，短句准、CPU 快）或 paraformer。"""

    def __init__(
        self,
        kind: str,
        model_dir: str,
        num_threads: int = 2,
        use_itn: bool = True,
        language: str = "zh",
        provider: str = "cpu",
    ):
        try:
            import numpy as np
            import sherpa_onnx
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("需要 sherpa-onnx 与 numpy：pip install -r requirements.txt") from e
        if not os.path.isdir(model_dir):
            raise FileNotFoundError(f"第二遍识别模型目录不存在: {model_dir}")
        self.np = np
        self.kind = str(kind).lower()
        self.model_dir = model_dir
        tokens = _pick_file(model_dir, ["tokens.txt"], prefer="")
        if self.kind == "sense_voice":
            model = _pick_file(model_dir, ["model*.onnx", "model*.int8.onnx"], prefer="int8")
            self.rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=model, tokens=tokens, num_threads=int(num_threads),
                use_itn=bool(use_itn), language=str(language), provider=str(provider),
            )
        elif self.kind == "paraformer":
            model = _pick_file(model_dir, ["model*.onnx"], prefer="int8")
            self.rec = sherpa_onnx.OfflineRecognizer.from_paraformer(
                paraformer=model, tokens=tokens, num_threads=int(num_threads), provider=str(provider),
            )
        else:
            raise ValueError(f"不支持的 rescore.kind: {kind}（可选 sense_voice / paraformer）")

    @property
    def name(self) -> str:
        return f"rescore:{self.kind}"

    def transcribe(self, pcm: bytes, sample_rate: int = 16000) -> str:
        np = self.np
        if len(pcm) < 2:
            return ""
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        s = self.rec.create_stream()
        s.accept_waveform(int(sample_rate), x)
        self.rec.decode_stream(s)
        r = s.result
        text = r if isinstance(r, str) else getattr(r, "text", "")
        return (text or "").strip()


# -------------------------------------------------------------------------- factory
def build_recognizer(cfg: dict) -> Recognizer:
    """按 config.asr 构造识别器。kind: mock | sherpa。"""
    cfg = cfg or {}
    kind = str(cfg.get("kind", "mock")).lower()
    if kind == "mock":
        return MockRecognizer(
            text=str(cfg.get("mock_text", "息屏")),
            char_ms=float(cfg.get("mock_char_ms", 200.0)),
            rescore_text=cfg.get("mock_rescore_text") or None,
        )
    if kind == "sherpa":
        model_dir = str(cfg.get("model_dir", ""))
        rescorer = None
        rcfg = cfg.get("rescore") or {}
        if rcfg.get("enabled"):
            rescorer = SherpaOfflineRescorer(
                kind=str(rcfg.get("kind", "sense_voice")),
                model_dir=str(rcfg.get("model_dir", "")),
                num_threads=int(rcfg.get("num_threads", cfg.get("num_threads", 2))),
                use_itn=bool(rcfg.get("use_itn", True)),
                language=str(rcfg.get("language", "zh")),
            )
        return SherpaStreamingRecognizer(
            model_dir=model_dir,
            num_threads=int(cfg.get("num_threads", 2)),
            decoding_method=str(cfg.get("decoding_method", "greedy_search")),
            provider=str(cfg.get("provider", "cpu")),
            rescorer=rescorer,
        )
    raise ValueError(f"不支持的 asr.kind: {kind}（可选 mock / sherpa）")
