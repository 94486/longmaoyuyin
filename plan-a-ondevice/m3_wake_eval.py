#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.8 唤醒词「龙猫龙猫」专项调参：改 wake 行的 :score 与 #threshold，统计各条件下的唤醒召回与误触。

用法:
  python m3_wake_eval.py --sweep                     # 跑内置网格（多进程）
  python m3_wake_eval.py --score 2.0 --thr 0.08 --paths 8 --amb   # 单组（含实录环境 60s×3）
  python m3_wake_eval.py --score 2.0 --thr 0.06 --paths 8 --cmd   # 附带命令词语料回归
"""
import argparse
import glob
import io
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m1_eval13 as E

WAKE_SETS = ["wake_clean", "wake_n10", "wake_n5", "wake_babble10", "wake_rev10"]
NEG_SETS = ["wake_neg", "hard_neg", "neg_short", "neg_noise10"]
CMD_SETS = ["tts", "tts_noise10", "tts_noise5", "alias2"]
OUTDIR = os.path.join(HERE, "m0_audio", "wake_tune")


def write_kw(score, thr, tag):
    os.makedirs(OUTDIR, exist_ok=True)
    lines = io.open(os.path.join(HERE, "assets", "keywords.txt"), encoding="utf-8").read().splitlines()
    out = []
    hit = 0
    for ln in lines:
        if ln.strip().startswith("l óng") or "@wake__" in ln:
            parts = [p for p in ln.split() if not p.startswith(":") and not p.startswith("#")]
            # 保留 token 与 @wake__龙猫龙猫，重建 :score #thr
            out.append(" ".join(parts[:-1] + [":%.2f" % score, "#%.2f" % thr, parts[-1]]))
            hit += 1
        else:
            out.append(ln)
    assert hit == 1, hit
    path = os.path.join(OUTDIR, "kw_%s.txt" % tag)
    io.open(path, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
    return path


def load_set(name):
    d = os.path.join(HERE, "m0_audio", name)
    fs = [f for f in sorted(glob.glob(os.path.join(d, "*"))) if f.lower().endswith((".wav", ".mp3"))]
    return [(os.path.basename(f), E.load_wav16k(f)) for f in fs]


def eval_wake(sp, clips):
    hit = wrong = miss = 0
    miss_names = []
    for name, d in clips:
        h = E.run_file(sp, d)
        if h and h[0] == "wake":
            hit += 1
        elif h:
            wrong += 1
            miss_names.append(name + "->" + ",".join(h[:2]))
        else:
            miss += 1
            miss_names.append(name)
    return hit, wrong, miss, miss_names


def eval_neg(sp, clips):
    false = []
    for name, d in clips:
        h = E.run_file(sp, d)
        if h:
            false.append(name + "->" + ",".join(h[:2]))
    return len(false), false


def eval_cmd(sp, clips):
    ok = 0
    for name, d in clips:
        exp = name.split("__")[0]
        h = E.run_file(sp, d)
        if h and h[0] == exp:
            ok += 1
    return ok, len(clips)


def run_one(args):
    score, thr, paths, with_amb, with_cmd = args
    tag = "s%.2f_t%.2f_p%d" % (score, thr, paths)
    kw = write_kw(score, thr, tag)
    sp = E.make_spotter(kw, 0.25, 1.0, paths)
    res = {"score": score, "thr": thr, "paths": paths, "sets": {}, "neg": {}}
    for s in WAKE_SETS:
        clips = load_set(s)
        hit, wrong, miss, names = eval_wake(sp, clips)
        res["sets"][s] = {"hit": hit, "wrong": wrong, "miss": miss, "total": len(clips), "miss_names": names}
    for s in NEG_SETS:
        clips = load_set(s)
        n, names = eval_neg(sp, clips)
        res["neg"][s] = {"false": n, "total": len(clips), "names": names}
    if with_amb:
        amb_hits = []
        for fn in sorted(glob.glob(os.path.join(HERE, "dev_test", "amb?_p3.wav"))):
            d = E.load_wav16k(fn)
            h = E.run_file(sp, d)
            # 用连续流（run_file 每 0.1s 处理；尾部 0.7s 已含）
            amb_hits.append((os.path.basename(fn), h[:5], len(h)))
        res["amb"] = amb_hits
    if with_cmd:
        res["cmd"] = {}
        for s in CMD_SETS:
            clips = load_set(s)
            ok, n = eval_cmd(sp, clips)
            res["cmd"][s] = {"ok": ok, "total": n}
    return res


def fmt(r):
    parts = []
    for s in WAKE_SETS:
        v = r["sets"][s]
        parts.append("%s %d/%d%s" % (s.replace("wake_", ""), v["hit"] + v["wrong"], v["total"],
                                     ("!w%d" % v["wrong"]) if v["wrong"] else ""))
    negs = " ".join("%s=%d" % (k.replace("wake_", "").replace("neg_", ""), v["false"]) for k, v in r["neg"].items())
    line = "[s%.2f t%.2f p%d] %s | %s" % (r["score"], r["thr"], r["paths"], " ".join(parts), negs)
    if "amb" in r:
        line += " | amb=" + str([(a[0], a[2]) for a in r["amb"]])
    if "cmd" in r:
        line += " | cmd " + " ".join("%s %d/%d" % (k, v["ok"], v["total"]) for k, v in r["cmd"].items())
    return line


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--score", type=float, default=2.0)
    ap.add_argument("--thr", type=float, default=0.08)
    ap.add_argument("--paths", type=int, default=8)
    ap.add_argument("--amb", action="store_true")
    ap.add_argument("--cmd", action="store_true")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--tag", default="")
    ap.add_argument("--scores", default="")
    ap.add_argument("--thrs", default="0.08")
    ap.add_argument("--paths-list", default="8")
    a = ap.parse_args()
    t0 = time.time()
    if a.sweep:
        cfgs = []
        if a.scores:
            for sc in [float(x) for x in a.scores.split(",")]:
                for thr in [float(x) for x in a.thrs.split(",")]:
                    for pp in [int(x) for x in a.paths_list.split(",")]:
                        cfgs.append((sc, thr, pp, False, False))
        else:
            for thr in (0.04, 0.06, 0.08, 0.10, 0.12, 0.14):
                cfgs.append((2.0, thr, 8, False, False))
            for sc in (1.6, 2.5, 3.0):
                for thr in (0.06, 0.08, 0.10):
                    cfgs.append((sc, thr, 8, False, False))
        results = []
        with ProcessPoolExecutor(max_workers=5) as ex:
            futs = [ex.submit(run_one, c) for c in cfgs]
            for f in as_completed(futs):
                r = f.result()
                results.append(r)
                print(fmt(r), flush=True)
        results.sort(key=lambda r: (r["score"], r["thr"], r["paths"]))
        out = os.path.join(OUTDIR, "sweep_%s.json" % (a.tag or time.strftime("%H%M%S")))
        json.dump(results, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))
    else:
        r = run_one((a.score, a.thr, a.paths, a.amb, a.cmd))
        print(fmt(r))
        if a.amb:
            for x in r["amb"]:
                print("   amb", x[0], "hits=%d" % x[2], x[1])
        if a.cmd:
            print("   cmd", r["cmd"])
        out = os.path.join(OUTDIR, "single_%s.json" % (a.tag or ("s%.2f_t%.2f_p%d" % (a.score, a.thr, a.paths))))
        json.dump(r, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
