#!/usr/bin/env python
"""把 m4_hi_gen 的「你好龙猫」语料做成与 v1.9 相同的输入条件。

正样本：
  hi_rate_{clean,n10,n5,babble10,rev10}   77 条/组
  hi_pause_{clean,n10,rev10}              24 条/组
  hi_gap_{clean,n10,babble10}             64 条/组
负样本（干净 + 10 dB 粉噪）：
  hi_neg_{hello,split,conf,longsplit}_{clean,n10}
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

RAW = os.path.join(HERE, "m0_audio", "raw_hi")
OUT = os.path.join(HERE, "m0_audio")


def write_set(name, items):
    d = os.path.join(OUT, name)
    os.makedirs(d, exist_ok=True)
    for fn in os.listdir(d):
        os.remove(os.path.join(d, fn))
    for fn, y in items:
        sf.write(os.path.join(d, fn), y, SR, subtype="PCM_16")


def mix_pos(sub, conds, seed0, bab):
    files = sorted(f for f in glob.glob(os.path.join(RAW, sub, "*")) if f.lower().endswith((".wav", ".mp3")))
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


def mix_neg(sub, pfx, seed0):
    files = sorted(f for f in glob.glob(os.path.join(RAW, sub, "*")) if f.lower().endswith((".wav", ".mp3")))
    clean, n10 = [], []
    for i, f in enumerate(files):
        base = os.path.splitext(os.path.basename(f))[0] + ".wav"
        x = scale_peak(load_wav16k(f), TARGET_PEAK)
        rng = np.random.default_rng(seed0 + i)
        clean.append((base, agc(x)))
        n10.append((base, agc(add_noise(x, pink_noise(len(x), rng), 10.0))))
    return clean, n10


def main():
    bab = make_babble()
    for sub, pfx, conds, seed0 in [
        ("hiwakerate", "hi_rate", ["clean", "n10", "n5", "babble10", "rev10"], 5000),
        ("hiwakepause", "hi_pause", ["clean", "n10", "rev10"], 6000),
        ("hiwakegap", "hi_gap", ["clean", "n10", "babble10"], 7000),
    ]:
        sets = mix_pos(sub, conds, seed0, bab)
        for c, v in sets.items():
            name = "%s_%s" % (pfx, c)
            write_set(name, v)
            print(name, len(v))
    for sub, pfx, seed0 in [
        ("neghi_hello", "hi_neg_hello", 8000),
        ("neghi_split", "hi_neg_split", 8100),
        ("neghi_conf", "hi_neg_conf", 8200),
        ("neglong_split", "hi_neg_longsplit", 8300),
    ]:
        c, n = mix_neg(sub, pfx, seed0)
        write_set(pfx + "_clean", c)
        write_set(pfx + "_n10", n)
        print(pfx, len(c), len(n))


if __name__ == "__main__":
    main()
