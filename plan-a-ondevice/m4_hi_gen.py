#!/usr/bin/env python
"""候选唤醒词「你好龙猫」离线评测语料（不碰设备）。

正样本（与 v1.9 的「龙猫龙猫」语料同结构）：
  raw_hi/hiwakerate/  11 音色（8 大陆 + 3 台湾腔）× 7 语速（-60/-45/-30/+40/+55/+70/+90）
  raw_hi/hiwakepause/ 8 音色 × 3 语速（-30/0/+30）读「你好，龙猫」
  raw_hi/hiwakegap/   8 音色 × 2 语速，单读「你好」+单读「龙猫」，中间静音 0.15/0.30/0.50/0.80 s
负样本（× 2 音色 Xiaoxiao / Yunxi）：
  raw_hi/neghi_hello/  16 句日常「你好…」（不含龙猫）
  raw_hi/neghi_split/  12 句「你好，…龙猫…」（你好与龙猫同句但不相邻）
  raw_hi/neghi_conf/   16 条近音/同音/顺序颠倒的短句（你好龙猫猫、你好熊猫、龙猫你好、你好聋猫…）
  raw_hi/neglong_split/ 12 句「龙猫…龙猫」（用于对比旧唤醒词的同类分隔句误触）
"""
import asyncio
import os
import sys

import numpy as np
import soundfile as sf
import edge_tts

ROOT = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(ROOT, "m0_audio", "raw_hi")
RAW_RATE = os.path.join(ROOT, "m0_audio", "raw_rate", "_single")

VOICES11 = [
    "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural",
    "zh-CN-YunxiNeural", "zh-CN-YunxiaNeural", "zh-CN-YunyangNeural",
    "zh-CN-liaoning-XiaobeiNeural", "zh-CN-shaanxi-XiaoniNeural",
    "zh-TW-HsiaoChenNeural", "zh-TW-HsiaoYuNeural", "zh-TW-YunJheNeural",
]
RATES_EXT = ["-60%", "-45%", "-30%", "+40%", "+55%", "+70%", "+90%"]
VOICES8 = VOICES11[:8]
PAUSE_RATES = ["-30%", "+0%", "+30%"]
GAPS = [0.15, 0.30, 0.50, 0.80]
GAP_RATES = ["+0%", "+30%"]
NEG_VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"]

HELLO = [
    "你好，请问现在几点了？", "你好，我想点一份外卖。", "你好，今天天气怎么样？",
    "你好厉害啊，这么难都做对了。", "你好吗？好久不见。", "你好，这里是客服中心。",
    "你好，麻烦帮我查一下订单。", "你好，欢迎光临本店。", "你好，请问地铁站怎么走？",
    "你好，我需要办理一张银行卡。", "你好，请稍等一下。", "你好，我是新来的同事。",
    "你好，很高兴认识你。", "你好，请问这附近有超市吗？", "你好，帮我接一下人工服务。",
    "你好，你的快递到了。",
]
SPLIT = [
    "你好，我想买一个龙猫玩偶。", "你好，请问龙猫这部电影在哪里能看？", "你好，这只龙猫玩偶多少钱？",
    "你好，我想给女儿买一只龙猫抱枕。", "你好，请问龙猫是哪个导演的作品？", "你好，我在找一款龙猫图案的手机壳。",
    "你好，能帮我看看这个龙猫公仔吗？", "你好，我想订一个龙猫主题的蛋糕。", "你好，请问龙猫一般能长多大？",
    "你好，我朋友很喜欢宫崎骏的龙猫。", "你好，这件龙猫图案的衣服有别的颜色吗？", "你好，我想了解一下龙猫的饲养方法。",
]
CONF = [
    "你好小猫", "你好熊猫", "你好老猫", "你好龙猫猫", "你好龙猫龙", "你好龙马", "龙猫你好", "你好聋猫",
    "你好绒猫", "你好龙帽", "你好笼猫", "你好隆猫", "你好龙毛", "喂，龙猫", "嗨，龙猫", "你好，狼猫",
]
LONGSPLIT = [
    "龙猫这部电影里，那只小龙猫特别可爱。", "我买了一只龙猫玩偶，朋友又送了一只龙猫抱枕。",
    "长毛龙猫需要经常梳毛，短毛龙猫就好打理多了。", "她在画龙猫，旁边的妹妹也在画龙猫。",
    "商店里的龙猫周边很多，我最喜欢那只胖龙猫。", "你知道龙猫吗？其实龙猫是毛丝鼠的俗称。",
    "电影里的龙猫会飞，现实中的龙猫不会飞。", "这只龙猫在睡觉，那只龙猫正在吃东西。",
    "我想买龙猫贴纸，还想买龙猫钥匙扣。", "弟弟说龙猫很可爱，我也觉得龙猫很可爱。",
    "龙猫在雨里等公交车的画面很经典，龙猫的耳朵也很可爱。", "我小的时候特别喜欢看龙猫，长大后还是喜欢看龙猫。",
]


def slug(s):
    return s.replace("%", "").replace("+", "p").replace("-", "m")


async def synth(sem, text, voice, rate, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return True
    err = None
    async with sem:
        for _ in range(4):
            try:
                await edge_tts.Communicate(text, voice, rate=rate).save(path)
                return True
            except Exception as e:
                err = e
                await asyncio.sleep(1.0)
        print("FAIL", os.path.basename(path), repr(err), file=sys.stderr)
        return False


def trim(x, th_db=-38.0):
    hop = 160
    e = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2) + 1e-12) for i in range(0, len(x) - hop, hop)])
    th = (np.max(e) + 1e-9) * (10 ** (th_db / 20.0))
    idx = np.where(e > th)[0]
    if len(idx) == 0:
        return x
    a = max(0, idx[0] * hop - 400)
    b = min(len(x), (idx[-1] + 1) * hop + 400)
    return x[a:b]


async def main():
    for sub in ("hiwakerate", "hiwakepause", "hiwakegap", "_single", "neghi_hello", "neghi_split", "neghi_conf", "neglong_split"):
        os.makedirs(os.path.join(RAW, sub), exist_ok=True)
    sem = asyncio.Semaphore(4)
    jobs = []

    for v in VOICES11:
        for r in RATES_EXT:
            jobs.append(synth(sem, "你好龙猫", v, r, os.path.join(RAW, "hiwakerate", "hiwakerate__%s__%s.mp3" % (v, slug(r)))))
    for v in VOICES8:
        for r in PAUSE_RATES:
            jobs.append(synth(sem, "你好，龙猫", v, r, os.path.join(RAW, "hiwakepause", "hiwakepause__%s__%s.mp3" % (v, slug(r)))))
        for r in GAP_RATES:
            jobs.append(synth(sem, "你好", v, r, os.path.join(RAW, "_single", "nihao__%s__%s.mp3" % (v, slug(r)))))

    def add_neg(sub, pfx, sents):
        for i, s in enumerate(sents):
            for v in NEG_VOICES:
                jobs.append(synth(sem, s, v, "+0%", os.path.join(RAW, sub, "%s%02d__%s.mp3" % (pfx, i, v))))

    add_neg("neghi_hello", "neghihello", HELLO)
    add_neg("neghi_split", "neghisplit", SPLIT)
    add_neg("neghi_conf", "neghiconf", CONF)
    add_neg("neglong_split", "neglongsplit", LONGSPLIT)

    res = await asyncio.gather(*jobs)
    print("synth ok=%d fail=%d" % (sum(1 for x in res if x), sum(1 for x in res if not x)), flush=True)

    # 拼「你好」+ 静音 + 「龙猫」
    n = 0
    for v in VOICES8:
        for r in GAP_RATES:
            fp1 = os.path.join(RAW, "_single", "nihao__%s__%s.mp3" % (v, slug(r)))
            fp2 = os.path.join(RAW_RATE, "single__%s__%s.mp3" % (v, slug(r)))
            if not (os.path.exists(fp1) and os.path.exists(fp2)):
                print("MISSING", fp1, fp2)
                continue
            x1, sr = sf.read(fp1, dtype="float32")
            x2, _ = sf.read(fp2, dtype="float32")
            if x1.ndim > 1:
                x1 = x1.mean(axis=1)
            if x2.ndim > 1:
                x2 = x2.mean(axis=1)
            x1 = trim(x1)
            x2 = trim(x2)
            for g in GAPS:
                y = np.concatenate([x1, np.zeros(int(g * sr), dtype=np.float32), x2])
                tag = "g%03d__%s" % (int(g * 1000), slug(r))
                sf.write(os.path.join(RAW, "hiwakegap", "hiwakegap__%s__%s.wav" % (v, tag)), y, sr, subtype="PCM_16")
                n += 1
    for sub in ("hiwakerate", "hiwakepause", "hiwakegap", "neghi_hello", "neghi_split", "neghi_conf", "neglong_split"):
        d = os.path.join(RAW, sub)
        fs = [f for f in os.listdir(d) if f.lower().endswith((".wav", ".mp3"))]
        print(sub, len(fs))


if __name__ == "__main__":
    asyncio.run(main())
