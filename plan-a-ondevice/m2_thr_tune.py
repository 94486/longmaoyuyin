#!/usr/bin/env python
"""v1.6 短命令词阈值扫描：把 2 字短词的 #threshold 提高，看 alias2/tts 召回与 hard_neg/neg 误触。
用法: python m2_thr_tune.py --phrases 继续,播放,... --thrs 0.14,0.18,0.22,0.26
"""
import argparse, glob, io, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m1_eval13 as E

def build_kw(base_lines, short, thr, out):
    lines = []
    for ln in base_lines:
        if ln.startswith("#") or not ln.strip():
            lines.append(ln); continue
        ph = ln.split("@")[-1].split("__")[-1].strip() if "@" in ln else ""
        if ph in short:
            parts = ln.split()
            for i, p in enumerate(parts):
                if p.startswith("#"):
                    parts[i] = "#%.2f" % thr
                elif p.startswith(":"):
                    pass
            ln = " ".join(parts)
        lines.append(ln)
    io.open(out, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")

def files_for(setname, ids):
    fs = []
    for f in sorted(glob.glob(os.path.join(HERE, "m0_audio", setname, "*"))):
        if not f.lower().endswith((".mp3", ".wav")): continue
        base = os.path.basename(f)
        if ids is None or base.split("__")[0] in ids:
            fs.append(f)
    return fs

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phrases", required=True)
    ap.add_argument("--thrs", default="0.14,0.18,0.22,0.26")
    ap.add_argument("--paths", type=int, default=8)
    ap.add_argument("--sets", default="alias2,tts,hard_neg,hard_neg_noise15,neg_noise15")
    a = ap.parse_args()
    short = set(x.strip() for x in a.phrases.split(",") if x.strip())
    base = io.open(os.path.join(HERE, "assets", "keywords.txt"), encoding="utf-8").read().splitlines()
    ids = {"play_pause","screen_off","screen_off","mute","open_cast","open_settings","open_tomato","next","confirm_shutdown","shutdown",
           "vol_up","vol_down","bright_up","bright_down","home","open_music"}
    cache = {}
    for T in [float(x) for x in a.thrs.split(",")]:
        kw = os.path.join(HERE, "m0_audio", "kwvar", "tune_%.2f.txt" % T)
        os.makedirs(os.path.dirname(kw), exist_ok=True)
        build_kw(base, short, T, kw)
        sp = E.make_spotter(kw, 0.25, 1.0, a.paths)
        res = {}
        for name in a.sets.split(","):
            fs = files_for(name, ids) if name in ("alias2", "tts") else files_for(name, None)
            hit = tot = 0; bad = []
            for f in fs:
                base_n = os.path.basename(f)
                exp = base_n.split("__")[0]
                h = E.run_file(sp, E.load_wav16k(f))
                if name in ("alias2", "tts"):
                    if exp.startswith("neg"): continue
                    tot += 1
                    if h and h[0] == exp: hit += 1
                    elif h: bad.append((base_n, h[:1]))
                else:
                    if h: bad.append((base_n, h[:2]))
            res[name] = (hit, tot, bad)
            print("[T=%.2f] %-16s hit=%s/%s (%.1f%%) neg/err=%d %s" % (
                T, name, res[name][0], res[name][1], 100.0*res[name][0]/max(1,res[name][1]), len(bad),
                bad[:5]), flush=True)
    print("done")

if __name__ == "__main__":
    main()
