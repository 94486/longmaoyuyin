#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""候选唤醒词对比：「你好龙猫」vs「龙猫龙猫」（纯离线）。

用法:
  python m4_hi_eval.py --word hi --score 4.0 --thr 0.03 --paths 10 --detail
  python m4_hi_eval.py --word hi --sweep --scores 2.0,3.0,4.0,4.5,5.0 --thrs 0.02,0.03,0.05,0.08 --paths-list 10 --tag hi1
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
from m3_wake_eval import load_set

TOKENS = {"long": "l óng m āo l óng m āo", "hi": "n ǐ h ǎo l óng m āo"}
WORDS = {"long": "龙猫龙猫", "hi": "你好龙猫"}
OUTDIR = os.path.join(HERE, "m0_audio", "wake_tune")

HI_SETS = [
    "hi_rate_clean", "hi_rate_n10", "hi_rate_n5", "hi_rate_babble10", "hi_rate_rev10",
    "hi_pause_clean", "hi_pause_n10", "hi_pause_rev10",
    "hi_gap_clean", "hi_gap_n10", "hi_gap_babble10",
]
HI_NEG = [
    "hi_neg_hello_clean", "hi_neg_hello_n10", "hi_neg_split_clean", "hi_neg_split_n10",
    "hi_neg_conf_clean", "hi_neg_conf_n10", "hi_neg_longsplit_clean", "hi_neg_longsplit_n10",
]
OLD_NEG = ["wake_neg", "hard_neg", "neg_short", "neg_noise10"]


def make_kw(word, score, thr, tag):
    lines = io.open(os.path.join(HERE, "assets", "keywords.txt"), encoding="utf-8").read().splitlines()
    out = []
    hit = 0
    for ln in lines:
        if "@wake__" in ln:
            out.append("%s :%.2f #%.2f @wake__%s" % (TOKENS[word], score, thr, WORDS[word]))
            hit += 1
        else:
            out.append(ln)
    assert hit == 1, hit
    os.makedirs(OUTDIR, exist_ok=True)
    p = os.path.join(OUTDIR, "kw_hi_%s_%s.txt" % (word, tag))
    io.open(p, "w", encoding="utf-8", newline="\n").write("\n".join(out) + "\n")
    return p


def eval_pos(sp, clips):
    hit = wrong = 0
    miss, wrongs = [], []
    for name, d in clips:
        h = E.run_file(sp, d)
        if h and h[0] == "wake":
            hit += 1
        elif h:
            wrong += 1
            wrongs.append(name + "->" + ",".join(h[:2]))
        else:
            miss.append(name)
    return hit, wrong, miss, wrongs


def eval_neg(sp, clips):
    wake_false, cmd_false = [], []
    for name, d in clips:
        h = E.run_file(sp, d)
        if not h:
            continue
        (wake_false if h[0] == "wake" else cmd_false).append(name + "->" + ",".join(h[:2]))
    return wake_false, cmd_false


def run_one(args):
    word, score, thr, paths, with_neg, with_old = args
    tag = "%s_s%.2f_t%.2f_p%d" % (word, score, thr, paths)
    kw = make_kw(word, score, thr, tag)
    sp = E.make_spotter(kw, 0.25, 1.0, paths)
    res = {"word": word, "word_cn": WORDS[word], "score": score, "thr": thr, "paths": paths, "pos": {}, "neg": {}, "oldneg": {}}
    sets = HI_SETS if word == "hi" else []
    for s in sets:
        clips = load_set(s)
        hit, wrong, miss, wrongs = eval_pos(sp, clips)
        by = {}
        for name, _ in clips:
            parts = name.split("__")
            key = parts[-1].rsplit(".", 1)[0] if ("rate" in s or "pause" in s) else parts[2] + "_" + parts[-1].rsplit(".", 1)[0]
            by.setdefault(key, [0, 0])
            by[key][1] += 1
        for name, _ in clips:
            parts = name.split("__")
            key = parts[-1].rsplit(".", 1)[0] if ("rate" in s or "pause" in s) else parts[2] + "_" + parts[-1].rsplit(".", 1)[0]
            if name not in set(miss) and not any(w.startswith(name + "->") for w in wrongs):
                by[key][0] += 1
        res["pos"][s] = {"hit": hit, "wrong": wrong, "miss": miss, "wrongs": wrongs, "total": len(clips), "by": by}
    if with_neg:
        for s in HI_NEG:
            wf, cf = eval_neg(sp, load_set(s))
            res["neg"][s] = {"wake_false": wf, "cmd_false": cf, "total": len(load_set(s))}
    if with_old:
        for s in OLD_NEG:
            wf, cf = eval_neg(sp, load_set(s))
            res["oldneg"][s] = {"wake_false": wf, "cmd_false": cf, "total": len(load_set(s))}
    return res


def fmt(r):
    line = "[%s s%.2f t%.2f p%d]" % (r["word_cn"], r["score"], r["thr"], r["paths"])
    if r["pos"]:
        tot = sum(v["hit"] for v in r["pos"].values())
        n = sum(v["total"] for v in r["pos"].values())
        line += " POS %d/%d | " % (tot, n) + " ".join(
            "%s=%d/%d%s" % (k.replace("hi_", "").replace("rate_", "r_").replace("pause_", "p_").replace("gap_", "g_"),
                            v["hit"] + v["wrong"], v["total"], ("!w%d" % v["wrong"]) if v["wrong"] else "")
            for k, v in r["pos"].items())
    if r["neg"]:
        wf = sum(len(v["wake_false"]) for v in r["neg"].values())
        cf = sum(len(v["cmd_false"]) for v in r["neg"].values())
        line += " | NEGwake=%d cmd=%d" % (wf, cf)
    if r["oldneg"]:
        wf = sum(len(v["wake_false"]) for v in r["oldneg"].values())
        cf = sum(len(v["cmd_false"]) for v in r["oldneg"].values())
        line += " | OLDwake=%d cmd=%d" % (wf, cf)
    return line


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--word", default="hi", choices=["hi", "long"])
    ap.add_argument("--score", type=float, default=4.0)
    ap.add_argument("--thr", type=float, default=0.03)
    ap.add_argument("--paths", type=int, default=10)
    ap.add_argument("--neg", action="store_true")
    ap.add_argument("--old", action="store_true")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--scores", default="4.0")
    ap.add_argument("--thrs", default="0.03")
    ap.add_argument("--paths-list", default="10")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    t0 = time.time()
    if a.sweep:
        cfgs = []
        for sc in [float(x) for x in a.scores.split(",")]:
            for th in [float(x) for x in a.thrs.split(",")]:
                for pp in [int(x) for x in a.paths_list.split(",")]:
                    cfgs.append((a.word, sc, th, pp, a.neg, a.old))
        results = []
        with ProcessPoolExecutor(max_workers=min(6, len(cfgs))) as ex:
            futs = [ex.submit(run_one, c) for c in cfgs]
            for f in as_completed(futs):
                r = f.result()
                results.append(r)
                print(fmt(r), flush=True)
        results.sort(key=lambda r: (r["score"], r["thr"], r["paths"]))
        out = os.path.join(OUTDIR, "hi_sweep_%s.json" % (a.tag or time.strftime("%H%M%S")))
        json.dump(results, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))
    else:
        r = run_one((a.word, a.score, a.thr, a.paths, a.neg, a.old))
        print(fmt(r))
        if a.detail:
            for s, v in r["pos"].items():
                print("  %-20s %d/%d wrong=%d %s" % (s, v["hit"], v["total"], v["wrong"],
                      " ".join("%s:%d/%d" % (k, x, y) for k, (x, y) in sorted(v["by"].items()))))
                if v["miss"]:
                    print("     MISS", [x.split("__", 1)[1] for x in v["miss"]])
                if v["wrongs"]:
                    print("     WRONG", v["wrongs"])
            for grp in ("neg", "oldneg"):
                for s, v in r[grp].items():
                    print("  NEG %-22s wake=%d cmd=%d /%d" % (s, len(v["wake_false"]), len(v["cmd_false"]), v["total"]))
                    if v["wake_false"]:
                        print("     WAKE_FALSE", v["wake_false"])
        out = os.path.join(OUTDIR, "hi_single_%s.json" % (a.tag or ("%s_s%.2f_t%.2f_p%d" % (a.word, a.score, a.thr, a.paths))))
        json.dump(r, io.open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("wrote", out, "in %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
