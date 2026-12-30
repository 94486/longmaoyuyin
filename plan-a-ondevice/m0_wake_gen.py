#!/usr/bin/env python
"""v1.8 唤醒词专项语料：龙猫龙猫 多音色/语速/音高 + 单「龙猫」易混负样本。

输出：
  m0_audio/wake_set/   唤醒正样本（8 音色 × 5 语速 + 4 音色 × 2 音高 = 48 条）
  m0_audio/wake_neg/   单「龙猫」/谐音混淆句负样本（16 句 × 2 音色 = 32 条）
"""
import asyncio
import os
import sys

import edge_tts

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_POS = os.path.join(ROOT, "m0_audio", "wake_set")
OUT_NEG = os.path.join(ROOT, "m0_audio", "wake_neg")

VOICES = [
    "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural",
    "zh-CN-YunxiNeural", "zh-CN-YunxiaNeural", "zh-CN-YunyangNeural",
    "zh-CN-liaoning-XiaobeiNeural", "zh-CN-shaanxi-XiaoniNeural",
]
RATES = ["-30%", "-15%", "+0%", "+15%", "+30%"]
PITCH_VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural"]
PITCHES = ["-20Hz", "+20Hz"]

NEG_SENTS = [
    "龙猫是一部很好看的动画电影。",
    "我小时候特别喜欢看龙猫。",
    "这只龙猫玩偶真可爱。",
    "周末我们去看龙猫吧。",
    "龙猫这种动物其实叫毛丝鼠。",
    "他画了一只胖乎乎的龙猫。",
    "商店里摆满了龙猫的周边。",
    "长毛龙猫需要经常梳毛。",
    "笼子里的小龙猫正在睡觉。",
    "龙猫的耳朵小小的很可爱。",
    "我最喜欢的角色是龙猫。",
    "电视里正在播放龙猫的片段。",
    "朋友送了我一个龙猫抱枕。",
    "龙猫在雨里等公交车的画面很经典。",
    "这家咖啡店的拉花是龙猫。",
    "妹妹抱着龙猫玩偶睡着了。",
]
NEG_VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"]


def slug(s):
    return s.replace("%", "").replace("+", "p").replace("-", "m")


async def synth(sem, text, voice, rate, pitch, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return True
    err = None
    async with sem:
        for _ in range(4):
            try:
                kw = {"rate": rate}
                if pitch:
                    kw["pitch"] = pitch
                await edge_tts.Communicate(text, voice, **kw).save(path)
                return True
            except Exception as e:
                err = e
                await asyncio.sleep(1.0)
        print("FAIL", os.path.basename(path), repr(err), file=sys.stderr)
        return False


async def main():
    os.makedirs(OUT_POS, exist_ok=True)
    os.makedirs(OUT_NEG, exist_ok=True)
    sem = asyncio.Semaphore(4)
    jobs = []
    for v in VOICES:
        for r in RATES:
            name = "wake__%s__%s.wav" % (v, slug(r))
            jobs.append((synth(sem, "龙猫龙猫", v, r, None, os.path.join(OUT_POS, name))))
    for v in PITCH_VOICES:
        for p in PITCHES:
            name = "wake__%s__r0__%s.wav" % (v, slug(p))
            jobs.append((synth(sem, "龙猫龙猫", v, "+0%", p, os.path.join(OUT_POS, name))))
    for i, s in enumerate(NEG_SENTS):
        for v in NEG_VOICES:
            name = "negwk%02d__%s.wav" % (i, v)
            jobs.append((synth(sem, s, v, "+0%", None, os.path.join(OUT_NEG, name))))
    print("jobs", len(jobs), flush=True)
    res = await asyncio.gather(*jobs)
    print("ok", sum(1 for x in res if x), "fail", sum(1 for x in res if not x), flush=True)
    print("pos", len(os.listdir(OUT_POS)), "neg", len(os.listdir(OUT_NEG)))


if __name__ == "__main__":
    asyncio.run(main())
