"""方案 B NAS 服务端入口（b0.4）。

用法（在 plan-b-nas/server 目录下）：
    cp config.example.json config.json     # 填 devices[].sn / token；asr.kind=mock 可先跑通链路
    python -m app.main --config config.json
    curl -s http://127.0.0.1:8766/health

常用覆盖参数：--port / --health-port / --asr mock|sherpa / --mock-text 息屏 / --speech-db -40 / --silence-ms 300
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from typing import Optional

from .asr import build_recognizer
from .config import load_config
from .net import Server
from .nlu import Nlu

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.dirname(HERE)


def create_server(cfg: dict) -> Server:
    nlu_cfg = cfg.get("nlu") or {}
    nlu = Nlu.from_file(
        nlu_cfg["commands"],
        contains_min_len=int(nlu_cfg.get("contains_min_len", 3)),
        fuzzy_min_len=int(nlu_cfg.get("fuzzy_min_len", 4)),
        fuzzy_max_dist=int(nlu_cfg.get("fuzzy_max_dist", 1)),
        homophone=bool(nlu_cfg.get("homophone", True)),
    )
    recognizer = build_recognizer(cfg.get("asr") or {})
    return Server(cfg, recognizer, nlu)


async def _run(srv: Server) -> None:
    await srv.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass  # Windows 事件循环不支持 add_signal_handler
    try:
        await stop.wait()
    finally:
        await srv.stop()


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="方案 B NAS 服务端（端侧门控 + NAS 识别 + 端侧执行）")
    default_cfg = os.environ.get("DV_NAS_CONFIG") or os.path.join(SERVER_DIR, "config.json")
    if not os.environ.get("DV_NAS_CONFIG") and not os.path.isfile(default_cfg):
        alt = os.path.join(SERVER_DIR, "config.example.json")
        if os.path.isfile(alt):
            default_cfg = alt
    ap.add_argument("--config", default=default_cfg, help="配置文件路径（JSON），默认 server/config.json")
    ap.add_argument("--host", help="覆盖 server.host")
    ap.add_argument("--port", type=int, help="覆盖 server.port（协议端口，默认 8765）")
    ap.add_argument("--health-port", type=int, help="覆盖 server.health_port（默认 8766）")
    ap.add_argument("--admin-host", help="覆盖 admin.host（管理页监听地址，仅局域网）")
    ap.add_argument("--admin-port", type=int, help="覆盖 admin.port（管理页端口，默认 8767）")
    ap.add_argument("--asr", choices=["mock", "sherpa"], help="覆盖 asr.kind")
    ap.add_argument("--mock-text", help="覆盖 asr.mock_text（仅 mock）")
    ap.add_argument("--speech-db", type=float, help="覆盖 vad.speech_db")
    ap.add_argument("--silence-ms", type=float, help="覆盖 vad.silence_ms")
    ap.add_argument("--max-session-s", type=float, help="覆盖 server.max_session_s")
    ap.add_argument("--log-level", default="INFO", help="DEBUG / INFO / WARNING")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if not os.path.isfile(args.config):
        print(f"配置文件不存在: {args.config}\n先执行: cp config.example.json config.json 并填 devices[].sn / token", file=sys.stderr)
        return 2
    cfg = load_config(args.config)
    if args.host:
        cfg["server"]["host"] = args.host
    if args.port:
        cfg["server"]["port"] = args.port
    if args.health_port:
        cfg["server"]["health_port"] = args.health_port
    cfg.setdefault("admin", {})
    if args.admin_host:
        cfg["admin"]["host"] = args.admin_host
    if args.admin_port:
        cfg["admin"]["port"] = args.admin_port
    if args.asr:
        cfg["asr"]["kind"] = args.asr
    if args.mock_text is not None:
        cfg["asr"]["mock_text"] = args.mock_text
    if args.speech_db is not None:
        cfg["vad"]["speech_db"] = args.speech_db
    if args.silence_ms is not None:
        cfg["vad"]["silence_ms"] = args.silence_ms
    if args.max_session_s is not None:
        cfg["server"]["max_session_s"] = args.max_session_s

    logging.basicConfig(level=getattr(logging, str(args.log_level).upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        srv = create_server(cfg)
    except Exception as e:  # noqa: BLE001 - 启动失败给出可读原因
        print(f"启动失败: {e}", file=sys.stderr)
        return 1
    try:
        asyncio.run(_run(srv))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
