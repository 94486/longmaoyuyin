import glob, io, os, sys
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
import m1_eval13 as E
from m2_thr_tune import build_kw
short=set("继续,播放,暂停,静音,投屏,设置,番茄,切歌,息屏,关屏,锁屏,确认,确定,关机".split(","))
ids={"play_pause","screen_off","mute","open_cast","open_settings","open_tomato","next","confirm_shutdown","shutdown"}
base=io.open(os.path.join(HERE,"assets","keywords.txt"),encoding="utf-8").read().splitlines()
for T in (0.14,0.20,0.26):
    kw=os.path.join(HERE,"m0_audio","kwvar","tune_%.2f.txt"%T)
    if not os.path.exists(kw): build_kw(base,short,T,kw)
    sp=E.make_spotter(kw,0.25,1.0,8)
    for setname in ("alias2","tts_noise5","tts_noise10"):
        fs=[f for f in sorted(glob.glob(os.path.join(HERE,"m0_audio",setname,"*"))) if f.lower().endswith((".mp3",".wav")) and os.path.basename(f).split("__")[0] in ids]
        per={}; miss=[]
        for f in fs:
            b=os.path.basename(f); parts=b.split("__"); exp=parts[0]
            ph=parts[1] if len(parts)>=4 else exp
            h=E.run_file(sp,E.load_wav16k(f))
            ok=bool(h) and h[0]==exp
            per.setdefault(ph,[0,0]); per[ph][0]+=ok; per[ph][1]+=1
            if not ok: miss.append(b)
        print("T=%.2f %-11s short=%d/%d  misses=%s"%(T,setname,sum(v[0] for v in per.values()),len(fs),miss[:8]),flush=True)
