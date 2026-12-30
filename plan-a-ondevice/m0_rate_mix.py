#!/usr/bin/env python
"""把 m0_rate_gen 的语料做成与 v1.8 相同的输入条件（峰值 -15 dBFS + 粉噪/人声/混响 + peakagc）。

输出（m0_audio/ 下）：
  rate_clean / rate_n10 / rate_n5 / rate_babble10 / rate_rev10   （77 条：11 音色 × 7 语速）
  pause_clean / pause_n10 / pause_rev10                          （24 条：逗号停顿）
  gap_clean / gap_n10 / gap_babble10                             （64 条：0.15~0.80 s 静音间隔）
"""
import glob
import os
import sys

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "dev_test"))
from m1_eval13 import load_wav16k
from peakagc_proto import process as agc
from m0_wake_mix import pink_noise, reverb, scale_peak, add_noise, make_babble, SR, TARGET_PEAK

RAW = os.path.join(HERE, "m0_audio", "raw_rate")
OUT = os.path.join(HERE, "m0_audio")


def write_set(name, items):
    d = os.path.join(OUT, name)
    os.makedirs(d, exist_ok=True)
    for fn in os.listdir(d):
        os.remove(os.path.join(d, fn))
    for fn, y in items:
        sf.write(os.path.join(d, fn), y, SR, subtype="PCM_16")


def build(sub, conds, seed0, bab, only=None):
    files = sorted(f for f in glob.glob(os.path.join(RAW, sub, "*")) if f.lower().endswith((".wav", ".mp3")))
    if only:
        files = [f for f in files if only(os.path.basename(f))]
    sets = {c: [] for c in conds}
    for i, f in enumerate(files):
        base = os.path.splitext(os.path.basename(f))[0] + ".wav"
        x = scale_peak(load_wav16k(f), TARGET_PEAK)
        rng = np.random.default_rng(seed0 + i)
        if "clean" in sets:
            sets["clean"].append((base, agc(x)))
        if "n10" in sets:
            sets["n10"].append((base, agc(add_noise(x, pink_noise(len(x), rng), 10.0))))
        if "n5" in sets:
            sets["n5"].append((base, agc(add_noise(x, pink_noise(len(x), rng), 5.0))))
        if "babble10" in sets:
            off = int(rng.integers(0, max(1, len(bab) - len(x) - 1)))
            b = bab[off:off + len(x)]
            if len(b) < len(x):
                b = np.pad(b, (0, len(x) - len(b)))
            sets["babble10"].append((base, agc(add_noise(x, b, 10.0))))
        if "rev10" in sets:
            sets["rev10"].append((base, agc(add_noise(reverb(x, rng), pink_noise(len(x), rng), 10.0))))
    return sets


def main():
    bab = make_babble()
    plan = [
        ("wakerate", "rate", ["clean", "n10", "n5", "babble10", "rev10"], 2000),
        ("wakepause", "pause", ["clean", "n10", "rev10"], 3000),
        ("wakegap", "gap", ["clean", "n10", "babble10"], 4000),
    ]
    for sub, pfx, conds, seed0 in plan:
        sets = build(sub, conds, seed0, bab)
        for c, v in sets.items():
            name = "%s_%s" % (pfx, c)
            write_set(name, v)
            print(name, len(v))


if __name__ == "__main__":
    main()
