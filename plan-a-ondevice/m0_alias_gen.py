import asyncio, os, sys
import edge_tts
ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "m0_audio", "alias")
VOICES = ["zh-CN-XiaoxiaoNeural", "zh-CN-YunxiNeural", "zh-CN-XiaoyiNeural", "zh-CN-YunjianNeural"]
RATES = ["+0%", "+20%", "-15%"]
ALIASES = [
    ("暂停", "play_pause"),
    ("返回桌面", "home"),
    ("关屏", "screen_off"),
    ("大点声", "vol_up"),
    ("小点声", "vol_down"),
]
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
    for phrase, tag in ALIASES:
        for v in VOICES:
            for r in RATES:
                fn = f"{tag}__{phrase}__{v}__{r.replace('+','p').replace('-','m')}.mp3"
                jobs.append(synth(sem, phrase, v, r, os.path.join(OUT, fn)))
    res = await asyncio.gather(*jobs)
    print("ok", sum(res), "/", len(res))
asyncio.run(main())
