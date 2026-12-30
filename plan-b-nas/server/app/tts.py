"""TTS 语音播报（P4 可选，当前默认不做——决策 D6/D10）。

协议 v1 预留了 down-link 的 speak / speak_end 帧；服务端未启用时不会下发任何下行音频。
若后续要做：在此实现 synthesize(text, sid) -> [(speak 头, PCM 帧...), speak_end]，
并在 config 增加 tts: {"enabled": true, "model_dir": "...", "kind": "vits|piper"}。
"""
from __future__ import annotations

ENABLED = False


def synthesize(text: str):  # pragma: no cover - P4 预留
    raise NotImplementedError("TTS 为 P4 可选功能，当前版本不启用（tts.enabled=false）")
