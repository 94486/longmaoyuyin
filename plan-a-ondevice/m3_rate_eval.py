#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.9 语速/停顿/口音鲁棒性评估（纯离线）：复用 v1.8 调参得到的 keywords.txt，
按指定 score/thr/paths 重建词表后统计 rate_* / pause_* / gap_* 与既有负样本。

用法:
  python m3_rate_eval.py --score 4.0 --thr 0.08 --paths 8 --tag cur
  python m3_rate_eval.py --sweep --scores 3.5,4.0,4.5,5.0,6.0 --thrs 0.06,0.08 --paths-list 8,10 --tag v19
"""
import argparse
import glob
import io
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m1_eval13 as E
from m3_wake_eval import write_kw, load_set, eval_wake, eval_neg

SETS = [
    "rate_clean", "rate_n10", "rate_n5", "rate_babble10", "rate_rev10",
    "pause_clean", "pause_n10", "pause_rev10",
    "gap_clean", "gap_n10", "gap_babble10",
]
NEG_SETS = ["wake_neg", "hard_neg", "neg_short", "neg_noise10"]
OUTDIR = os.path.join(HERE, "m0_audio", "wake_tune")


def tag_of(name, setname):
    """从文件名抽取语速/间隔标签，用于分组统计。"""
    parts = name.split("__")
    if setname.startswith("rate"):
        return parts[-1].rsplit(".", 1)[0]
    if setname.startswith("pause"):
        return parts[-1].rsplit(".", 1)[0]
    if setname.startswith("gap"):
        return parts[2] + "_" + parts[-1].rsplit(".", 1)[0] if len(parts) >= 4 else parts[-1]
    return ""


def run_one(args):
    score, thr, paths, with_neg = args
    tag = "r_s%.2f_t%.2f_p%d" % (score, thr, paths)
    kw = write_kw(score, thr, tag)
    sp = E.make_spotter(kw, 0.25, 1.0, paths)
    res = {"score": score, "thr": thr, "paths": paths, "sets": {}, "neg": {}}
    for s in SETS:
        clips = load_set(s)
        hit, wrong, miss, names = eval_wake(sp, clips)
        by = {}
        for name, _ in clips:
            t = tag_of(name, s)
            by.setdefault(t, [0, 0])
            by[t][1] += 1
        # 再跑一遍只统计命中分组（一次 run_file 已花过，直接复用命中名集合）
        miss_set = set(names)
        for name, _ in clips:
            t = tag_of(name, s)
            ok = name not in miss_set
            if ok:
                by[t][0] += 1
        res["sets"][s] = {"hit": hit, "wrong": wrong, "miss": miss, "total": len(clips),
                          "miss_names": names, "by": by}
    if with_neg:
        for s in NEG_SETS:
            clips = load_set(s)
            n, names = eval_neg(sp, clips)
            res["neg"][s] = {"false": n, "total": len(clips), "names": names}
    return res


def fmt(r):
    tot_h = tot_n = 0
    parts = []
    for s in SETS:
        v = r["sets"][s]
        tot_h += v["hit"] + v["wrong"]
        tot_n += v["total"]
        parts.append("%s=%d/%d" % (s.replace("rate_", "").replace("pause_", "p_").replace("gap_", "g_"),
                                   v["hit"] + v["wrong"], v["total"]))
    line = "[s%.2f t%.2f p%d] total %d/%d | %s" % (r["score"], r["thr"], r["paths"], tot_h, tot_n, " ".join(parts))
    if r["neg"]:
        line += " | NEG " + " ".join("%s=%d" % (k, v["false"]) for k, v in r["neg"].items())
    return line


def breakdown(r, key):
    v = r["sets"][key]
    return " ".join("%s:%d/%d" % (k, a, b) for k, (a, b) in sorted(v["by"].items()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--score", type=float, default=4.0)
    ap.add_argument("--thr", type=float, default=0.08)
    ap.add_argument("--paths", type=int, default=8)
    ap.add_argument("--neg", action="store_true")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--scores", default="4.0")
    ap.add_argument("--thrs", default="0.08")
    ap.add_argument("--paths-list", default="8")
    ap.add_argument("--tag", default="")
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    if a.sweep:
        cfgs = []
        for sc in [float(x) for x in a.scores.split(",")]:
            for th in [float(x) for x in a.thrs.split(",")]:
                for pp in [int(x) for x in a.paths_list.split(",")]:
                    cfgs.append((sc, th, pp, a.neg))
        results = []
        with ProcessPoolExecutor(max_workers=min(6, len(cfgs))) as ex:
            futs = [ex.submit(run_one, c) for c in cfgs]
            for f in as_completed(futs):
                r = f.result()
                results.append(r)
                print(fmt(r), flush=True)
        results.sort(key=lambda r: (r["score"], r["thr"], r["paths"]))
        out = os.path.join(OUTDIR, "rate_sweep_%s.json" % (a.tag or time.strftime("%H%M%S")))
        json.dump(results, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))
    else:
        r = run_one((a.score, a.thr, a.paths, a.neg))
        print(fmt(r))
        for s in SETS:
            v = r["sets"][s]
            print("  %-14s %d/%d  %s" % (s, v["hit"] + v["wrong"], v["total"], breakdown(r, s)))
            if a.detail and v["miss_names"]:
                for n in v["miss_names"]:
                    print("      MISS", n)
        if r["neg"]:
            for s, v in r["neg"].items():
                if v["names"]:
                    print("  NEG", s, v["names"])
        out = os.path.join(OUTDIR, "rate_single_%s.json" % (a.tag or ("s%.2f_t%.2f_p%d" % (a.score, a.thr, a.paths))))
        json.dump(r, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
