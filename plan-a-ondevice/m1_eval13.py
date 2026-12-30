#!/usr/bin/env python
"""v1.3 词表评测：按语料目录统计 命中/错配/漏检 与误触发。

用法:
  python m1_eval13.py --keywords assets/keywords_v13.txt --tag v13 --thr 0.25 --score 1.0 \
      --sets tts,tts_noise10,tts_noise15,tts_noise5,alias,alias2,neg_noise10,hard_neg
文件命名约定: <expected_id>__[phrase__]<voice>__<rate>.{mp3,wav}；expected_id 以 neg 开头视为负样本。
"""
import argparse
import glob
import json
import os
import time

import numpy as np
import soundfile as sf
import sherpa_onnx

HERE = os.path.dirname(os.path.abspath(__file__))
M = os.path.join(HERE, "assets", "model")
ENC = os.path.join(M, "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
DEC = os.path.join(M, "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
JOI = os.path.join(M, "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
TOK = os.path.join(M, "tokens.txt")


def make_spotter(kw_file, threshold, score, paths=4, trailing=1):
    return sherpa_onnx.KeywordSpotter(
        tokens=TOK, encoder=ENC, decoder=DEC, joiner=JOI,
        keywords_file=kw_file, num_threads=1, sample_rate=16000, feature_dim=80,
        max_active_paths=paths, keywords_score=score, keywords_threshold=threshold,
        num_trailing_blanks=trailing, provider="cpu", device=0,
    )


def load_wav16k(path):
    d, sr = sf.read(path, dtype="float32")
    if d.ndim > 1:
        d = d.mean(axis=1)
    if sr != 16000:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(16000, sr)
        d = resample_poly(d, 16000 // g, sr // g).astype(np.float32)
    return d


def run_file(spotter, samples, chunk=1600, tail_sec=0.7):
    s = spotter.create_stream()
    hits = []
    zeros = np.zeros(int(tail_sec * 16000), dtype=np.float32)
    for buf in (samples, zeros):
        for i in range(0, len(buf), chunk):
            seg = buf[i:i + chunk]
            if len(seg) < chunk:
                seg = np.concatenate([seg, np.zeros(chunk - len(seg), np.float32)])
            s.accept_waveform(16000, seg)
            while spotter.is_ready(s):
                spotter.decode_stream(s)
                r = spotter.get_result(s)
                if r:
                    kw = r.split("@")[-1].strip() if "@" in r else r.strip()
                    # v1.3 词表把 phrase 写成 id__中文说法（便于日志区分命中的是哪个别名）
                    if "__" in kw:
                        kw = kw.split("__")[0]
                    hits.append(kw)
                    spotter.reset_stream(s)
    return hits


def evaluate(spotter, set_name, wavs):
    files = sorted(glob.glob(os.path.join(wavs, "*")))
    files = [f for f in files if f.lower().endswith((".wav", ".mp3"))]
    rows = []
    per_phrase = {}
    for f in files:
        base = os.path.basename(f)
        parts = base.split("__")
        exp = parts[0]
        phrase = parts[1] if len(parts) >= 4 else ""
        d = load_wav16k(f)
        hits = run_file(spotter, d)
        first = hits[0] if hits else None
        ok = (first == exp) if not exp.startswith("neg") else (len(hits) == 0)
        wrong = (not exp.startswith("neg")) and bool(hits) and first != exp
        rows.append({"f": base, "exp": exp, "phrase": phrase, "hits": hits,
                     "ok": ok, "wrong": wrong})
        if phrase:
            k = (exp, phrase)
            per_phrase.setdefault(k, [0, 0, []])
            per_phrase[k][0] += 1
            if first == exp:
                per_phrase[k][1] += 1
            elif hits:
                per_phrase[k][2].append(base)
    return rows, per_phrase


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default=os.path.join(HERE, "assets", "keywords_v13.txt"))
    ap.add_argument("--tag", default="v13")
    ap.add_argument("--thr", type=float, default=0.25)
    ap.add_argument("--score", type=float, default=1.0)
    ap.add_argument("--paths", type=int, default=4)
    ap.add_argument("--sets", default="tts,tts_noise10,tts_noise15,tts_noise5,alias,alias2,neg_noise10,hard_neg")
    ap.add_argument("--json", default="")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    sp = make_spotter(a.keywords, a.thr, a.score, a.paths)
    summary = {"keywords": a.keywords, "thr": a.thr, "score": a.score, "paths": a.paths, "sets": {}}
    t0 = time.time()
    for name in a.sets.split(","):
        name = name.strip()
        if not name:
            continue
        d = os.path.join(HERE, "m0_audio", name)
        rows, per_phrase = evaluate(sp, name, d)
        pos = [r for r in rows if not r["exp"].startswith("neg")]
        neg = [r for r in rows if r["exp"].startswith("neg")]
        hit = sum(1 for r in pos if r["hits"] and r["hits"][0] == r["exp"])
        wrong = sum(1 for r in pos if r["hits"] and r["hits"][0] != r["exp"])
        miss = len(pos) - hit - wrong
        false_trig = sum(1 for r in neg if r["hits"])
        print("[%s] %-14s pos=%3d hit=%3d (%.1f%%) miss=%3d wrong=%2d | neg=%2d falseTrig=%d  (%.1fs)" % (
            a.tag, name, len(pos), hit, 100.0 * hit / max(1, len(pos)), miss, wrong,
            len(neg), false_trig, time.time() - t0))
        detail = {}
        for (exp, phrase), (tot, okc, bad) in sorted(per_phrase.items()):
            detail["%s|%s" % (exp, phrase)] = {"total": tot, "hit": okc, "bad": bad}
            if okc < tot and a.verbose:
                print("    %-14s %-8s %2d/%2d  misses=%s" % (exp, phrase, okc, tot, bad))
        if a.verbose:
            for r in rows:
                if r["hits"] and not r["ok"]:
                    print("    ! %-62s exp=%s hits=%s" % (r["f"][:62], r["exp"], r["hits"]))
                elif not r["hits"] and not r["exp"].startswith("neg"):
                    print("    - MISS %-57s exp=%s" % (r["f"][:57], r["exp"]))
        summary["sets"][name] = {"pos": len(pos), "hit": hit, "miss": miss, "wrong": wrong,
                                 "neg": len(neg), "false_trig": false_trig, "per_phrase": detail}
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fp:
            json.dump(summary, fp, ensure_ascii=False, indent=1)
    print("total %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
