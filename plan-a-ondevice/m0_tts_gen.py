#!/usr/bin/env python
"""用 edge-tts 生成 M0 离线评测语料：17 个关键词 x 4 个音色 x 3 种语速 + 负样本句子。"""
import asyncio
import os
import sys

import edge_tts

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "m0_audio", "tts")
VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural"]
RATES = ["+0%", "+20%", "-15%"]

NEG_SENTS = [
    "今天天气不错，我们吃完晚饭出去走一走吧。",
    "这部电视剧的剧情很精彩，演员的表演也很自然。",
    "听说周末会降温，记得多穿一件外套，别着凉了。",
    "高铁马上就要进站了，请带好随身物品准备下车。",
    "这家店的牛肉面味道很好，汤头浓郁，面条也很筋道。",
    "他每天早上六点半起床，先去公园跑两圈再回来吃早饭。",
    "会议改到下午三点，地点在二楼的大会议室。",
    "孩子最近在学画画，老师说他的色彩感非常好。",
    "小区门口新开了一家水果店，苹果和橙子都很新鲜。",
    "这部电影的特效做得很逼真，音效也特别震撼。",
]


def load_phrases():
    items = []
    with open(os.path.join(ROOT, "assets", "keywords_raw.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            phrase, tag = line.split("@")
            items.append((phrase.strip(), tag.strip()))
    return items


async def synth(sem, text, voice, rate, out_path):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
        return True
    async with sem:
        for attempt in range(4):
            try:
                c = edge_tts.Communicate(text, voice, rate=rate)
                await c.save(out_path)
                return True
            except Exception as e:
                await asyncio.sleep(1.0 + attempt)
                err = e
        print("FAIL", out_path, repr(err), flush=True)
        return False


async def main():
    os.makedirs(OUT, exist_ok=True)
    sem = asyncio.Semaphore(4)
    jobs = []
    for phrase, tag in load_phrases():
        for v in VOICES:
            for r in RATES:
                jobs.append((phrase, v, r, os.path.join(OUT, "%s__%s__%s.mp3" % (tag, v, r.replace("%", "").replace("+", "p").replace("-", "m")))))
    for i, s in enumerate(NEG_SENTS):
        for v in VOICES[:2]:
            jobs.append((s, v, "+0%", os.path.join(OUT, "neg%02d__%s.mp3" % (i, v))))
    print("jobs:", len(jobs), flush=True)
    res = await asyncio.gather(*[synth(sem, t, v, r, p) for (t, v, r, p) in jobs])
    print("ok:", sum(1 for x in res if x), "fail:", sum(1 for x in res if not x), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
