#!/usr/bin/env python
"""把 m0_audio/wake_set（48 条干净唤醒）做成 5 种条件，模拟真机前级后的输入：

  wake_clean     峰值归一到 -15 dBFS（= 运行时峰值 AGC 的目标电平）
  wake_n10       叠加粉噪，语音有效 RMS : 噪声 = 10 dB
  wake_n5        同上，5 dB
  wake_babble10  叠加人声背景（20 句无关 TTS 拼接），10 dB
  wake_rev10     先加 0.35 s 房间混响（湿 35%），再叠 10 dB 粉噪
所有条件最后都过一遍 dev_test/peakagc_proto.process（与 AudioSource.preProcess 对应）。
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

SR = 16000
SRC = os.path.join(HERE, "m0_audio", "wake_set")
OUT = os.path.join(HERE, "m0_audio")
TARGET_PEAK = 10 ** (-15.0 / 20.0)


def active_rms(x):
    hop = 800
    e = np.array([np.mean(x[i:i + hop] ** 2) for i in range(0, len(x) - hop, hop)])
    th = np.percentile(e, 60)
    return float(np.sqrt(np.mean(e[e >= th]) + 1e-12))


def pink_noise(n, rng):
    w = rng.standard_normal(n)
    sp = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    sp[1:] /= np.sqrt(f[1:])
    y = np.fft.irfft(sp, n)
    return y / (np.sqrt(np.mean(y * y)) + 1e-12)


def make_babble():
    parts = []
    for f in sorted(glob.glob(os.path.join(HERE, "m0_audio", "tts", "neg*"))):
        parts.append(load_wav16k(f))
        parts.append(np.zeros(int(0.4 * SR), np.float32))
    return np.concatenate(parts)


def scale_peak(x, peak):
    p = float(np.max(np.abs(x))) + 1e-9
    return (x * (peak / p)).astype(np.float32)


def add_noise(x, noise, snr_db):
    srms = active_rms(x)
    nrms = float(np.sqrt(np.mean(noise * noise)) + 1e-12)
    g = srms / (10 ** (snr_db / 20.0)) / nrms
    return (x + noise * g).astype(np.float32)


def reverb(x, rng):
    n = int(0.35 * SR)
    ir = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / n)
    ir[0] = 0.0
    ir /= np.sqrt(np.sum(ir * ir)) + 1e-9
    wet = np.convolve(x, ir)[:len(x)]
    return (0.78 * x + 0.42 * wet).astype(np.float32)


def write_set(name, items):
    d = os.path.join(OUT, name)
    os.makedirs(d, exist_ok=True)
    for fn, y in items:
        sf.write(os.path.join(d, fn), y, SR, subtype="PCM_16")


def main():
    files = sorted(glob.glob(os.path.join(SRC, "*.wav")))
    bab = make_babble()
    sets = {k: [] for k in ("wake_clean", "wake_n10", "wake_n5", "wake_babble10", "wake_rev10")}
    for i, f in enumerate(files):
        base = os.path.basename(f)
        x = load_wav16k(f)
        x = scale_peak(x, TARGET_PEAK)
        rng = np.random.default_rng(1000 + i)
        sets["wake_clean"].append((base, agc(x)))

        # 10 dB 粉噪
        n1 = pink_noise(len(x), rng)
        sets["wake_n10"].append((base, agc(add_noise(x, n1, 10.0))))

        # 5 dB 粉噪
        n2 = pink_noise(len(x), rng)
        sets["wake_n5"].append((base, agc(add_noise(x, n2, 5.0))))

        # 人声背景 10 dB
        off = int(rng.integers(0, max(1, len(bab) - len(x) - 1)))
        b = bab[off:off + len(x)]
        if len(b) < len(x):
            b = np.pad(b, (0, len(x) - len(b)))
        sets["wake_babble10"].append((base, agc(add_noise(x, b, 10.0))))

        # 混响 + 10 dB 粉噪
        n3 = pink_noise(len(x), rng)
        sets["wake_rev10"].append((base, agc(add_noise(reverb(x, rng), n3, 10.0))))

    for k, v in sets.items():
        write_set(k, v)
        print(k, len(v))


if __name__ == "__main__":
    main()
