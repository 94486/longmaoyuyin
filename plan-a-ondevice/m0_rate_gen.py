#!/usr/bin/env python
"""v1.9 唤醒词语速/停顿/口音鲁棒性语料（纯离线，不碰设备）。

输出到 m0_audio/raw_rate/：
  wakerate/   11 个普通话音色（8 大陆 + 3 台湾腔）× 7 档语速：-60/-45/+40/+55/+70/+90/-30%
  wakepause/  8 音色 × 3 语速（-30/0/+30）× 文本「龙猫，龙猫」（句中逗号停顿）
  wakegap/    8 音色 × 2 语速（0/+30），两个「龙猫」之间插入 0.15/0.30/0.50/0.80 s 静音
所有文件命名：<id>__<voice>__<tag>.mp3（与 m3_wake_eval 的命名约定一致）。
"""
import asyncio
import os
import sys

import numpy as np
import soundfile as sf
import edge_tts

ROOT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(ROOT, "m0_audio", "raw_rate")

VOICES11 = [
    "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural",
    "zh-CN-YunxiNeural", "zh-CN-YunxiaNeural", "zh-CN-YunyangNeural",
    "zh-CN-liaoning-XiaobeiNeural", "zh-CN-shaanxi-XiaoniNeural",
    "zh-TW-HsiaoChenNeural", "zh-TW-HsiaoYuNeural", "zh-TW-YunJheNeural",
]
RATES_EXT = ["-60%", "-45%", "-30%", "+40%", "+55%", "+70%", "+90%"]
VOICES8 = VOICES11[:8]
PAUSE_RATES = ["-30%", "+0%", "+30%"]
GAPS = [0.15, 0.30, 0.50, 0.80]
GAP_RATES = ["+0%", "+30%"]


def slug(s):
    return s.replace("%", "").replace("+", "p").replace("-", "m")


async def synth(sem, text, voice, rate, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return True
    err = None
    async with sem:
        for _ in range(4):
            try:
                await edge_tts.Communicate(text, voice, rate=rate).save(path)
                return True
            except Exception as e:
                err = e
                await asyncio.sleep(1.0)
        print("FAIL", os.path.basename(path), repr(err), file=sys.stderr)
        return False


def trim(x, th_db=-38.0):
    hop = 160
    e = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2) + 1e-12) for i in range(0, len(x) - hop, hop)])
    th = (np.max(e) + 1e-9) * (10 ** (th_db / 20.0))
    idx = np.where(e > th)[0]
    if len(idx) == 0:
        return x
    a = max(0, idx[0] * hop - 400)
    b = min(len(x), (idx[-1] + 1) * hop + 400)
    return x[a:b]


async def main():
    for sub in ("wakerate", "wakepause", "wakegap", "_single"):
        os.makedirs(os.path.join(RAW, sub), exist_ok=True)
    sem = asyncio.Semaphore(4)

    # 1) 语速扩展
    jobs = []
    for v in VOICES11:
        for r in RATES_EXT:
            p = os.path.join(RAW, "wakerate", "wakerate__%s__%s.mp3" % (v, slug(r)))
            jobs.append(synth(sem, "龙猫龙猫", v, r, p))

    # 2) 句中逗号停顿
    for v in VOICES8:
        for r in PAUSE_RATES:
            p = os.path.join(RAW, "wakepause", "wakepause__%s__%s.mp3" % (v, slug(r)))
            jobs.append(synth(sem, "龙猫，龙猫", v, r, p))

    # 3) 单「龙猫」用于拼静音间隔
    for v in VOICES8:
        for r in GAP_RATES:
            p = os.path.join(RAW, "_single", "single__%s__%s.mp3" % (v, slug(r)))
            jobs.append(synth(sem, "龙猫", v, r, p))

    res = await asyncio.gather(*jobs)
    print("synth ok=%d fail=%d" % (sum(1 for x in res if x), sum(1 for x in res if not x)), flush=True)

    # 4) 拼接两个「龙猫」+ 静音
    n = 0
    for v in VOICES8:
        for r in GAP_RATES:
            fp = os.path.join(RAW, "_single", "single__%s__%s.mp3" % (v, slug(r)))
            if not os.path.exists(fp):
                continue
            x, sr = sf.read(fp, dtype="float32")
            if x.ndim > 1:
                x = x.mean(axis=1)
            x = trim(x)
            for g in GAPS:
                sil = np.zeros(int(g * sr), dtype=np.float32)
                y = np.concatenate([x, sil, x])
                tag = "g%03d__%s" % (int(g * 1000), slug(r))
                out = os.path.join(RAW, "wakegap", "wakegap__%s__%s.wav" % (v, tag))
                sf.write(out, y, sr, subtype="PCM_16")
                n += 1
    for sub in ("wakerate", "wakepause", "wakegap"):
        d = os.path.join(RAW, sub)
        fs = [f for f in os.listdir(d) if f.lower().endswith((".wav", ".mp3"))]
        print(sub, len(fs))


if __name__ == "__main__":
    asyncio.run(main())
