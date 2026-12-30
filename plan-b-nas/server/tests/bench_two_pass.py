"""两遍识别 + NLU 基准（真实模型，离线回放 wav）。

用法（在 server 目录下）：
  python tests/bench_two_pass.py --wavs "../../plan-a-ondevice/m0_audio/tts_noise10/*__p0.wav"
  python tests/bench_two_pass.py --wavs ".../*__p0.wav" --no-homophone   # 关闭同音兜底做 A/B
  python tests/bench_two_pass.py --wavs "..." --no-early                # 关闭提前端点估算

统计口径：
  - 真值 = 文件名 `__` 前的命令 id；样本为 16k/mono/16-bit wav（单条只含一条命令的说法）。
  - first_ok：第一遍流式文本经 NLU 命中真值命令；second_ok：第二遍重识别文本命中真值命令。
  - 估计时延 = ep + rescore_ms（ep：若流式文本已精确命中可提前收尾的说法则 160ms，否则 300ms；
    rescore 用本机实测耗时）。只统计 second_ok 或文本非空的样本。
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.asr import build_recognizer  # noqa: E402
from app.config import load_config  # noqa: E402
from app.nlu import Nlu  # noqa: E402


def read_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), path
        return w.readframes(w.getnframes())


def pct(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
    return s[k]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "config.json"))
    ap.add_argument("--wavs", required=True, help="wav glob（文件名 `id__*.wav`）")
    ap.add_argument("--no-homophone", action="store_true")
    ap.add_argument("--no-rescore", action="store_true", help="只跑第一遍（快速）")
    ap.add_argument("--no-early", action="store_true", help="不估算提前端点")
    ap.add_argument("--max", type=int, default=0)
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    asr = dict(cfg["asr"])
    rec = build_recognizer(asr)
    nlu_cfg = cfg.get("nlu") or {}
    nlu = Nlu.from_file(nlu_cfg["commands"], homophone=not args.no_homophone)
    files = sorted(glob.glob(args.wavs))
    if args.max:
        files = files[: args.max]
    # 语料文件名沿用 A 的旧命令名：映射到 B 的命令 id；唤醒词不是命令，跳过
    alias = {"next": "next_track", "prev": "prev_track", "confirm_shutdown": "confirm_yes"}
    skip = {"wake"}
    picked = []
    for f in files:
        raw = os.path.basename(f).split("__")[0]
        if raw in skip:
            continue
        picked.append((f, alias.get(raw, raw)))
    files = picked
    if not files:
        print("no wav matched:", args.wavs)
        return 2

    tot = collections.Counter()
    lat = []
    miss = []
    t_load = 0.0
    for f, cid in files:
        pcm = read_pcm(f)
        st = rec.open()
        t0 = time.time()
        for i in range(0, len(pcm), 1280):
            st.feed(pcm[i:i + 1280])
        t1 = st.finish()
        t_stream = (time.time() - t0) * 1000.0
        r1 = nlu.match(t1 or "")
        two = rec.two_pass and not args.no_rescore
        if two:
            ta = time.time()
            t2 = rec.rescore(pcm)
            ms = (time.time() - ta) * 1000.0
        else:
            t2, ms = "", 0.0
        r2 = nlu.match(t2 or "")
        use = r2 if (two and t2 and t2.strip()) else r1
        if use is None and two and t2:
            use = r1
        hit2 = use is not None and use.cmd == cid
        hit1 = r1 is not None and r1.cmd == cid

        early = (not args.no_early) and nlu.can_early_end(t1 or "")
        ep = 160.0 if early else 300.0
        tot["n"] += 1
        tot["first_ok"] += int(hit1)
        tot["second_ok"] += int(hit2)
        tot["early"] += int(early)
        tot["homophone"] += int(bool(use and use.match == "homophone"))
        if not hit2:
            miss.append((cid, t1, t2, use.cmd if use else None, use.match if use else None))
        if t2 or t1:
            lat.append((ep + ms, ms, ep))
        tot["stream_ms"] += t_stream

    n = max(1, tot["n"])
    print("files=%d  first_ok=%d (%.1f%%)  second_ok=%d (%.1f%%)  homophone=%d  early_end=%d"
          % (tot["n"], tot["first_ok"], 100.0 * tot["first_ok"] / n,
             tot["second_ok"], 100.0 * tot["second_ok"] / n, tot["homophone"], tot["early"]))
    if not args.no_rescore:
        tot_all = [x[0] for x in lat]
        resc = [x[1] for x in lat]
        eps = [x[2] for x in lat]
        print("est. speech-end->final ms: P50=%.0f P95=%.0f (ep avg=%.0f, rescore P50=%.0f P95=%.0f)"
              % (pct(tot_all, 0.5), pct(tot_all, 0.95), sum(eps) / max(1, len(eps)),
                 pct(resc, 0.5), pct(resc, 0.95)))
    print("streaming decode avg=%.0f ms/utt" % (tot["stream_ms"] / n))
    for m in miss:
        print("  MISS %-14s | 1st=%-18s | 2nd=%-18s | nlu=%s(%s)" % m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
