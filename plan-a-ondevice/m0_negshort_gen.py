#!/usr/bin/env python
"""v1.6 短词日常语境负样本：把短命令词嵌进日常句子里，看子串误触发与阈值效果。"""
import asyncio, os, sys
import edge_tts
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "m0_audio", "neg_short")
VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural"]
SENTS = [
    "我们继续开会吧", "他继续往前走", "继续加油", "请继续讲", "继续说下去",
    "播放器坏了", "这个视频播放不了", "暂停营业", "比赛暂停十分钟",
    "手机静音了", "设置太麻烦了", "把手机投屏到电视", "番茄炒蛋很好吃",
    "自动切歌了", "屏幕锁屏密码忘了", "确认一下时间", "关机前记得保存",
    "现在开始播放音乐", "下一期节目更精彩", "上一曲是周杰伦的", "换个位置吧",
    "今天音量调节一下", "番茄很新鲜", "暂停一下，我接个电话",
]

async def one(sem, text, voice, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return
    async with sem:
        for _ in range(3):
            try:
                await edge_tts.Communicate(text, voice, rate="+0%").save(path)
                return
            except Exception as e:
                err = e
        print("FAIL", text, voice, err, file=sys.stderr)

async def main():
    os.makedirs(OUT, exist_ok=True)
    sem = asyncio.Semaphore(4)
    tasks = []
    for i, s in enumerate(SENTS):
        for v in VOICES:
            tasks.append(one(sem, s, v, os.path.join(OUT, "negshort%02d__%s.mp3" % (i, v))))
    await asyncio.gather(*tasks)
    print("done", len(os.listdir(OUT)))

asyncio.run(main())
