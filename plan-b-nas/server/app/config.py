"""配置加载：JSON（默认 ./config.json，可用 --config 或环境变量 DV_NAS_CONFIG 指定）。

配置为 JSON 而非 YAML：服务端核心只依赖 Python 标准库（NAS 容器里少一个依赖）。
相对路径（models / commands / data）按配置文件所在目录解析，方便容器挂载。
"""
from __future__ import annotations

import copy
import json
import os

DEFAULTS = {
    "server": {
        "host": "0.0.0.0",
        "port": 8765,
        "health_port": 8766,
        "hb_s": 2.0,             # 心跳间隔（秒）
        "rx_timeout_s": 6.0,     # 6 s 未收到任何帧判死
        "hello_timeout_s": 5.0,  # 连接后 5 s 内必须 hello
        "max_session_s": 20.0,   # 单会话上限（LISTEN 16 s + 余量）
        "drain_timeout_s": 5.0,  # 写缓冲 drain 超时：对端长时间不读（半开/卡死）→ 主动断开
    },
    "devices": [
        # {"sn": "SN-DEMO-0001", "token": "0123456789abcdef"}
    ],
    "asr": {
        "kind": "mock",           # mock | sherpa
        "mock_text": "息屏",       # mock 识别文本（测试链路用）
        "mock_char_ms": 200.0,
        "mock_rescore_text": "",   # 非空则模拟两遍识别：第二遍输出该文本
        "model_dir": "./models/streaming-zipformer",
        "num_threads": 2,
        "decoding_method": "greedy_search",
        "provider": "cpu",
        "rescore": {
            "enabled": False,      # 两遍识别开关（流式 partial + 离线重识别 final）
            "kind": "sense_voice", # sense_voice | paraformer
            "model_dir": "./models/sense-voice",
            "num_threads": 2,
            "use_itn": True,
            "language": "zh",
        },
    },
    "vad": {
        "speech_db": -40.0,       # 语音帧门限（dBFS）
        "min_speech_ms": 120.0,   # 至少累计多少毫秒语音才算「开口」
        "silence_ms": 300.0,      # 尾静音判定（端点）
        "early_enabled": True,    # 自适应提前端点：流式文本已是精确命令时缩短尾静音等待
        "early_silence_ms": 160.0,
    },
    "nlu": {
        "commands": "./commands.json",
        "contains_min_len": 3,
        "fuzzy_min_len": 4,
        "fuzzy_max_dist": 1,
        "homophone": True,        # 同音/近音兜底（需要 pypinyin；缺失时自动关闭）
    },
    "log": {
        "dir": "./data/logs",
        "save_audio": False,
        "audio_dir": "./data/audio",
    },
    "admin": {
        "enabled": False,             # L1 设备管理页 / 设备注册表开关
        "host": "0.0.0.0",            # 仅局域网：不要做公网端口映射
        "port": 8767,                 # 管理页 HTTP 端口
        "password": "",               # 管理口令（为空则管理页不启动）
        "registry": "./data/devices.json",  # 设备注册表（首次启动从 config.devices 导入）
    },
}

_REL_PATHS = [
    ("asr", "model_dir"),
    ("asr", "rescore", "model_dir"),
    ("nlu", "commands"),
    ("log", "dir"),
    ("log", "audio_dir"),
    ("admin", "registry"),
]


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _get(d: dict, path):
    cur = d
    for k in path:
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def _set(d: dict, path, value):
    cur = d
    for k in path[:-1]:
        cur = cur[k]
    cur[path[-1]] = value


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    cfg = deep_merge(DEFAULTS, raw)
    base = os.path.dirname(os.path.abspath(path))
    for p in _REL_PATHS:
        v = _get(cfg, p)
        if isinstance(v, str) and v and not os.path.isabs(v):
            _set(cfg, p, os.path.normpath(os.path.join(base, v)))
    return cfg
