# -*- coding: utf-8 -*-
"""v1.8 实验：给唤醒词增加声调变体是否提升方言/带噪召回（并检查误触）。"""
import io, json, os, sys
from concurrent.futures import ProcessPoolExecutor
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import m3_wake_eval as W
import m1_eval13 as E

BASE = io.open(os.path.join(HERE,'assets','keywords.txt'),encoding='utf-8').read().splitlines()
VARIANTS = {
 'none': [],
 'tone3': ['l ǒng m āo l ǒng m āo'],
 'tone134': ['l ōng m āo l ōng m āo','l ǒng m āo l ǒng m āo','l òng m āo l òng m āo'],
 'tone134_mao2': ['l ōng m āo l ōng m āo','l ǒng m āo l ǒng m āo','l òng m āo l òng m āo','l óng m áo l óng m áo'],
}

def run(args):
    name, score, thr, paths = args
    lines=[]
    for ln in BASE:
        if '@wake__' in ln:
            parts=[p for p in ln.split() if not p.startswith(':') and not p.startswith('#')]
            lines.append(' '.join(parts[:-1]+[':%.2f'%score,'#%.2f'%thr,parts[-1]]))
        else:
            lines.append(ln)
    for v in VARIANTS[name]:
        lines.append(v + ' :%.2f #%.2f @wake__龙猫龙猫' % (score, thr))
    kw=os.path.join(W.OUTDIR,'kw_var_%s_s%.1f_t%.2f_p%d.txt'%(name,score,thr,paths))
    io.open(kw,'w',encoding='utf-8',newline='\n').write('\n'.join(lines)+'\n')
    sp=E.make_spotter(kw,0.25,1.0,paths)
    res={'name':name,'score':score,'thr':thr,'sets':{},'neg':{}}
    for s in W.WAKE_SETS:
        clips=W.load_set(s); hit,wrong,miss,names=W.eval_wake(sp,clips)
        res['sets'][s]={'hit':hit,'wrong':wrong,'miss':miss,'total':len(clips),'miss_names':names}
    for s in ('wake_neg','hard_neg'):
        clips=W.load_set(s)
        false=[n for n,h in [(n,E.run_file(sp,d)) for n,d in clips] if h and any(x=='wake' for x in h[:1])]
        # 只看 wake 误触（命令词误触与本次改动无关）
        res['neg'][s]=false
    return res

if __name__=='__main__':
    jobs=[('none',3.5,0.10,8),('tone3',3.5,0.10,8),('tone134',3.5,0.10,8),('tone134_mao2',3.5,0.10,8),('tone134',3.0,0.10,8)]
    with ProcessPoolExecutor(max_workers=5) as ex:
        for r in ex.map(run, jobs):
            print(r['name'], r['score'], [ (k,v['hit']+v['wrong']) for k,v in r['sets'].items() ], 'wake_false:', {k:v for k,v in r['neg'].items() if v}, flush=True)
