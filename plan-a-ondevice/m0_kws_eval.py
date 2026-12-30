#!/usr/bin/env python
"""M0 离线评测：sherpa-onnx KWS 关键词命中率 / 延迟 / 误触发。

用法：
  python m0_kws_eval.py --keywords assets/keywords.txt --wavs m0_audio/tts --json out.json
  python m0_kws_eval.py --keywords model_dl/keywords.txt --wavs model_dl/test_wavs
"""
import argparse
import glob
import json
import os
import sys
import time

import numpy as np
import soundfile as sf
import sherpa_onnx

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "model")
ENC = os.path.join(MODEL_DIR, "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
DEC = os.path.join(MODEL_DIR, "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
JOI = os.path.join(MODEL_DIR, "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx")
TOK = os.path.join(MODEL_DIR, "tokens.txt")


def make_spotter(kw_file, threshold=0.25, score=1.0, threads=1, trailing=1):
    return sherpa_onnx.KeywordSpotter(
        tokens=TOK, encoder=ENC, decoder=DEC, joiner=JOI,
        keywords_file=kw_file, num_threads=threads,
        sample_rate=16000, feature_dim=80,
        max_active_paths=4, keywords_score=score, keywords_threshold=threshold,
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
    return d, sr


def run_file(spotter, samples, sr=16000, chunk=1600, tail_sec=0.9):
    """返回 [(keyword, hit_time_sec, audio_len_sec, latency_from_hit_sec)]。"""
    s = spotter.create_stream()
    hits = []
    zeros = np.zeros(int(tail_sec * sr), dtype=np.float32)
    total_s = len(samples) / sr
    pos = 0.0
    for part, buf in enumerate((samples, zeros)):
        i = 0
        while i < len(buf):
            seg = buf[i:i + chunk]
            i += chunk
            s.accept_waveform(sr, seg)
            pos += len(seg) / sr
            while spotter.is_ready(s):
                spotter.decode_stream(s)
                r = spotter.get_result(s)
                if r:
                    kw = r.split("@")[-1].strip() if "@" in r else r.strip()
                    hits.append((kw, round(min(pos, total_s), 2),
                                 round(total_s, 2), round(max(0.0, pos - total_s), 2)))
                    spotter.reset_stream(s)
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default=os.path.join(os.path.dirname(__file__), "model_dl", "keywords.txt"))
    ap.add_argument("--wavs", default=os.path.join(os.path.dirname(__file__), "model_dl", "test_wavs"))
    ap.add_argument("--threshold", type=float, default=0.25)
    ap.add_argument("--score", type=float, default=1.0)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--pattern", default="*.wav", help="wavs 目录下的文件匹配模式，如 *.mp3")
    ap.add_argument("--json", default="")
    ap.add_argument("--rtf", action="store_true", help="打印 CPU 实时率（单线程）")
    args = ap.parse_args()

    t0 = time.time()
    spotter = make_spotter(args.keywords, threshold=args.threshold, score=args.score, threads=args.threads)
    load_ms = (time.time() - t0) * 1000
    print("model loaded %.0f ms (threads=%d thr=%.2f score=%.2f)" % (load_ms, args.threads, args.threshold, args.score))

    files = sorted(glob.glob(os.path.join(args.wavs, args.pattern)))
    out = []
    for f in files:
        d, _ = load_wav16k(f)
        t1 = time.time()
        hits = run_file(spotter, d)
        dt = time.time() - t1
        rtf = dt / (len(d) / 16000.0)
        name = os.path.basename(f)
        print("%-28s len=%5.2fs hits=%s%s" % (
            name, len(d) / 16000.0,
            [(h[0], h[1], h[3]) for h in hits],
            (" rtf=%.3f" % rtf) if args.rtf else ""))
        out.append({"file": name, "dur": round(len(d) / 16000.0, 2),
                    "hits": [{"kw": h[0], "hit_t": h[1], "audiolen": h[2], "tail": h[3]} for h in hits],
                    "rtf": round(rtf, 4) if args.rtf else None})
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fp:
            json.dump({"keywords": args.keywords, "threshold": args.threshold,
                       "score": args.score, "threads": args.threads,
                       "load_ms": round(load_ms, 1), "results": out}, fp, ensure_ascii=False, indent=1)
    total_hits = sum(len(r["hits"]) for r in out)
    print("files=%d total_hits=%d" % (len(out), total_hits))


if __name__ == "__main__":
    main()
