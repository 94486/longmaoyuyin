#!/usr/bin/env python
"""v1.3 别名扩充语料：39 个新说法 x 4 音色 x 3 语速 -> m0_audio/alias2/"""
import asyncio
import os
import sys

import edge_tts

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "m0_audio", "alias2")
VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural"]
RATES = ["+0%", "+20%", "-15%"]
ALIASES = [
    ("锁屏", "screen_off"),
    ("关闭屏幕", "screen_off"),
    ("熄灭屏幕", "screen_off"),
    ("暂停播放", "play_pause"),
    ("继续播放", "play_pause"),
    ("开始播放", "play_pause"),
    ("继续", "play_pause"),
    ("停一下", "play_pause"),
    ("下一曲", "next"),
    ("下一首歌", "next"),
    ("切歌", "next"),
    ("换一首", "next"),
    ("上一曲", "prev"),
    ("上一首歌", "prev"),
    ("音量大一点", "vol_up"),
    ("调大音量", "vol_up"),
    ("声音大一点", "vol_up"),
    ("音量小一点", "vol_down"),
    ("调小音量", "vol_down"),
    ("声音小一点", "vol_down"),
    ("调亮一点", "bright_up"),
    ("屏幕亮一点", "bright_up"),
    ("调暗一点", "bright_down"),
    ("屏幕暗一点", "bright_down"),
    ("回到桌面", "home"),
    ("回主界面", "home"),
    ("返回主界面", "home"),
    ("回主页", "home"),
    ("系统设置", "open_settings"),
    ("设置", "open_settings"),
    ("听音乐", "open_music"),
    ("投屏", "open_cast"),
    ("番茄钟", "open_tomato"),
    ("打开番茄钟", "open_tomato"),
    ("番茄", "open_tomato"),
    ("确认", "confirm_shutdown"),
    ("确定", "confirm_shutdown"),
    ("确定关机", "confirm_shutdown"),
    ("静音模式", "mute"),
]


async def synth(sem, text, voice, rate, out_path):
    if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
        return True
    async with sem:
        err = None
        for attempt in range(5):
            try:
                c = edge_tts.Communicate(text, voice, rate=rate)
                await c.save(out_path)
                return True
            except Exception as e:
                err = e
                await asyncio.sleep(1.0 + attempt * 1.5)
        print("FAIL", out_path, repr(err), flush=True)
        return False


async def main():
    os.makedirs(OUT, exist_ok=True)
    sem = asyncio.Semaphore(8)
    jobs = []
    for phrase, tag in ALIASES:
        for v in VOICES:
            for r in RATES:
                fn = f"{tag}__{phrase}__{v}__{r.replace('+', 'p').replace('-', 'm')}.mp3"
                jobs.append(synth(sem, phrase, v, r, os.path.join(OUT, fn)))
    res = await asyncio.gather(*jobs)
    print("ok", sum(res), "/", len(res))


asyncio.run(main())
