"""NLU 单测：python -m unittest discover -s tests -v （在 plan-b-nas/server 下运行）"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.nlu import Nlu, levenshtein, normalize, parse_number  # noqa: E402

CMDS = os.path.join(ROOT, "commands.json")


class TestNormalizeAndNumbers(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize(" 打开 设置。 "), "打开设置")
        self.assertEqual(normalize("音量调到３０！"), "音量调到30")
        self.assertEqual(normalize("把音量设为百分之五十？"), "把音量设为百分之五十")
        self.assertEqual(normalize("Hello, 世界!"), "hello世界")
        self.assertEqual(normalize("?!。，"), "")

    def test_parse_number(self):
        cases = {
            "30": 30, "０": 0, "零": 0, "一": 1, "十": 10, "十五": 15, "二十": 20,
            "三十": 30, "五十": 50, "一百": 100, "一百二十": 120, "两百": 200, "二百零五": 205,
            "一千": 1000, "一半": 50,
        }
        for raw, want in cases.items():
            self.assertEqual(parse_number(raw), want, raw)
        for bad in ("abc", "", "半", "十百", "百百", "三四", None):
            self.assertIsNone(parse_number(bad), bad)

    def test_levenshtein(self):
        self.assertEqual(levenshtein("打开设置", "打开设置", 1), 0)
        self.assertEqual(levenshtein("打开设置", "打开设直", 1), 1)
        self.assertIsNone(levenshtein("打开设置", "打开音乐", 1))
        self.assertIsNone(levenshtein("abc", "abcdef", 2))


class TestNluTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nlu = Nlu.from_file(CMDS)

    def hit(self, text):
        r = self.nlu.match(text)
        self.assertIsNotNone(r, f"应命中但未命中: {text!r}")
        return r

    def test_table_loaded(self):
        st = self.nlu.stats()
        self.assertEqual(st["cmds"], 21)
        ids = {c.id for c in self.nlu.commands}
        self.assertEqual(ids, {
            "shutdown", "confirm_yes", "cancel", "listen_again", "screen_off", "home", "back",
            "play_pause", "next_track", "prev_track", "volume_set", "vol_up", "vol_down", "mute",
            "brightness_set", "bright_up", "bright_down", "open_settings", "open_music",
            "open_cast", "open_tomato",
        })
        confirm = [c for c in self.nlu.commands if c.id == "confirm_yes"][0]
        self.assertEqual(confirm.actions, ())
        self.assertEqual(confirm.risk, "safe")
        shutdown = [c for c in self.nlu.commands if c.id == "shutdown"][0]
        self.assertEqual(shutdown.risk, "confirm")
        self.assertEqual(shutdown.actions, ("power.shutdown",))

    # ---- pattern / params
    def test_volume_set(self):
        cases = {
            "音量调到三十": 30, "把音量设为五十": 50, "把音量调到百分之五十": 50,
            "音量调到一半": 50, "帮我把音量调到30": 30, "音量调到三十吧": 30, "请把音量调到三十啊": 30,
            "把音量设为100": 100, "声音调到一百": 100, "音量调到零": 0, "音量调到３０": 30,
            "音量调到150": 100, "音量调到最大": 100, "音量调到最小": 0, "声音开到最小": 0, "声音开到最大": 100,
        }
        for text, n in cases.items():
            r = self.hit(text)
            self.assertEqual(r.cmd, "volume_set", text)
            self.assertEqual(r.actions, [f"volume.set music {n}"], text)
            if r.match == "pattern":
                self.assertEqual(r.params, {"n": n}, text)

    def test_brightness_set(self):
        cases = {
            "亮度调到六十": 60, "亮度调到一半": 50, "把亮度设为一半": 50, "屏幕调到一半": 50,
            "屏幕调到百分之八十": 80, "亮度调到最亮": 100, "亮度调到最暗": 0, "亮度调到最大": 100,
            "亮度调到最小": 0, "把亮度调到200": 100,
        }
        for text, n in cases.items():
            r = self.hit(text)
            self.assertEqual(r.cmd, "brightness_set", text)
            self.assertEqual(r.actions, [f"brightness.set {n}"], text)

    def test_delta_levels(self):
        cases = {
            "大声一点": ("vol_up", "volume.delta music 1", "exact"),
            "大一点": ("vol_up", "volume.delta music 1", "exact"),
            "声音大很多": ("vol_up", "volume.delta music 3", "exact"),
            "音量调大很多": ("vol_up", "volume.delta music 3", "pattern"),
            "把声音调大": ("vol_up", "volume.delta music 1", "pattern"),
            "小声一点": ("vol_down", "volume.delta music -1", "exact"),
            "音量减": ("vol_down", "volume.delta music -1", "pattern"),
            "声音小很多": ("vol_down", "volume.delta music -3", "exact"),
            "把音量调小一点": ("vol_down", "volume.delta music -1", "pattern"),
            "音量调低很多": ("vol_down", "volume.delta music -3", "pattern"),
            "亮一点": ("bright_up", "brightness.delta 25", "exact"),
            "屏幕亮很多": ("bright_up", "brightness.delta 50", "pattern"),
            "暗一点": ("bright_down", "brightness.delta -25", "exact"),
            "暗很多": ("bright_down", "brightness.delta -50", "exact"),
            "把屏幕调暗一点": ("bright_down", "brightness.delta -25", "pattern"),
            "亮度调低很多": ("bright_down", "brightness.delta -50", "pattern"),
        }
        for text, (cmd, dsl, how) in cases.items():
            r = self.hit(text)
            self.assertEqual((r.cmd, r.actions[0], r.match), (cmd, dsl, how), text)

    # ---- exact / contains
    def test_exact_and_contains(self):
        cases = {
            "息屏": ("screen_off", "screen.off", "exact"),
            "息屏。": ("screen_off", "screen.off", "exact"),
            "把屏幕关掉": ("screen_off", "screen.off", "exact"),
            "帮我把屏幕关掉吧": ("screen_off", "screen.off", "contains"),
            "返回": ("back", "back", "exact"),
            "返回上一层": ("back", "back", "exact"),
            "返回桌面": ("home", "home", "exact"),
            "回到主界面": ("home", "home", "exact"),
            "退出应用": ("home", "home", "exact"),
            "打开设置": ("open_settings", "app.launch settings", "exact"),
            "请打开设置": ("open_settings", "app.launch settings", "contains"),
            " 打开 设置 ": ("open_settings", "app.launch settings", "exact"),
            "打开音乐": ("open_music", "app.launch music", "exact"),
            "打开投屏": ("open_cast", "app.launch cast", "exact"),
            "番茄钟": ("open_tomato", "app.launch tomato", "exact"),
            "下一首": ("next_track", "media.key next", "exact"),
            "上一曲": ("prev_track", "media.key prev", "exact"),
            "播放": ("play_pause", "media.key play_pause", "exact"),
            "继续听": ("listen_again", "listen", "exact"),
            "取消": ("cancel", "cancel", "exact"),
            "算了": ("cancel", "cancel", "exact"),
            "确认": ("confirm_yes", "", "exact"),
            "嗯": ("confirm_yes", "", "exact"),
            "静音": ("mute", "volume.mute music", "exact"),
            "关闭声音": ("mute", "volume.mute music", "exact"),
            "关机": ("shutdown", "power.shutdown", "exact"),
            "把设备关掉": ("shutdown", "power.shutdown", "exact"),
        }
        for text, (cmd, dsl, how) in cases.items():
            r = self.hit(text)
            self.assertEqual((r.cmd, r.actions[0] if r.actions else "", r.match), (cmd, dsl, how), text)

    def test_contains_score(self):
        r = self.hit("请打开设置")
        self.assertAlmostEqual(r.score, 0.8)
        r = self.hit("帮我把屏幕关掉吧")
        self.assertEqual(r.match, "contains")
        self.assertGreater(r.score, 0.5)

    # ---- fuzzy
    def test_fuzzy(self):
        # 闭 bì 与 掉 diào 声母/韵母差得远，同音兜底不接，走字形模糊（距离 1）
        r = self.hit("把屏幕关闭")
        self.assertEqual((r.cmd, r.match), ("screen_off", "fuzzy"))
        self.assertAlmostEqual(r.score, 0.8)
        # 制 zhì 与 置 zhì 同音同调 → 同音兜底 0.93（比字形模糊更可信）
        r = self.hit("打开设制")
        self.assertEqual((r.cmd, r.match, r.score), ("open_settings", "homophone", 0.93))

    # ---- homophone（同音 / 近音兜底）
    def test_homophone(self):
        cases = {
            "西平": ("screen_off", 0.93),        # xī píng == 息屏
            "西平。": ("screen_off", 0.93),
            "息屏吧": ("screen_off", 0.93),        # 去句尾语气词
            "按一点": ("bright_down", 0.93),      # àn yī diǎn == 暗一点
            "爱一点": ("bright_down", 0.86),      # ài vs àn 同声调近音（距离 1）
            "因两家": ("vol_up", 0.90),           # yīn liǎng jiā == 音量加
            "音量解": ("vol_down", 0.83),         # jiě vs jiǎn 同声调近音（距离 2；声调区分 加 tone1）
            "因谅解": ("vol_down", 0.83),
            "番茄食重": ("open_tomato", 0.90),     # 番茄时钟
            "把屏幕关悼": ("screen_off", 0.86),    # 悼 vs 掉 同声调近音
            "打开设制": ("open_settings", 0.93),
        }
        for text, (cmd, score) in cases.items():
            r = self.hit(text)
            self.assertEqual((r.cmd, r.match, r.score), (cmd, "homophone", score), text)
        # 歧义拒绝：「经谅解」与 音量加 / 音量减 距离相同 → 宁可不做
        self.assertIsNone(self.nlu.match("经谅解"))
        # 同音兜底不越过短词门槛：单字 / 无意义长句不受影响
        for bad in ["关机", "音量", "那个", "今天天气不错", "随便说点什么"]:
            r = self.nlu.match(bad)
            if r is not None:
                self.assertNotEqual(r.match, "homophone", bad)

    def test_early_end_whitelist(self):
        # 「息屏」可提前收尾；「确认」是「确认关机」的前缀，不可提前；「关机」可（直接进入确认窗）
        self.assertTrue(self.nlu.can_early_end("息屏"))
        self.assertTrue(self.nlu.can_early_end("打开设置。"))
        self.assertTrue(self.nlu.can_early_end("关机"))
        self.assertFalse(self.nlu.can_early_end("确认"))
        self.assertFalse(self.nlu.can_early_end(""))
        self.assertFalse(self.nlu.can_early_end("今天天气不错"))

    # ---- negatives（宁可不做，不可做错）
    def test_negatives(self):
        for text in [
            "今天天气不错", "你好", "龙猫龙猫", "音量", "屏幕", "关", "那个", "随便", "把", "打开",
            "音量调到", "我要返回一下", "把设置打开", "播放音乐", "", "   ", "。。。",
        ]:
            self.assertIsNone(self.nlu.match(text), f"不应命中: {text!r}")

    def test_short_say_not_contains(self):
        # 「返回」「设置」「投屏」「音量」等 ≤2 字说法只允许精确：嵌在长句里不应命中
        for text in ["我要返回一下", "这个设置在哪里", "我要投屏一下", "把音量稍微弄一下"]:
            self.assertIsNone(self.nlu.match(text), text)

    def test_ambiguous_contains_returns_none(self):
        data = {
            "version": 1,
            "commands": [
                {"id": "a", "label": "A", "say": ["红灯亮起来"], "actions": ["beep ok"]},
                {"id": "b", "label": "B", "say": ["绿灯亮起来"], "actions": ["beep err"]},
            ],
        }
        nlu = Nlu(data)
        # 两个同长度说法同时被包含 → 歧义 → None
        self.assertIsNone(nlu.match("红灯亮起来绿灯亮起来"))

    def test_contains_longest_wins(self):
        data = {
            "version": 1,
            "commands": [
                {"id": "a", "label": "A", "say": ["打开电视"], "actions": ["beep ok"]},
                {"id": "b", "label": "B", "say": ["打开电视盒子"], "actions": ["beep err"]},
            ],
        }
        nlu = Nlu(data)
        r = nlu.match("帮我打开电视盒子吧")
        self.assertEqual((r.cmd, r.match), ("b", "contains"))

    def test_clamp_false_rejects(self):
        data = {
            "version": 1,
            "commands": [
                {
                    "id": "x", "label": "X", "patterns": ["音量(?P<n>\\d{1,3})"],
                    "actions": ["volume.set music {n}"], "params": {"n": {"min": 0, "max": 100, "clamp": False}},
                },
            ],
        }
        nlu = Nlu(data)
        self.assertEqual(nlu.match("音量50").actions, ["volume.set music 50"])
        self.assertIsNone(nlu.match("音量150"))

    def test_load_validation(self):
        with self.assertRaises(ValueError):   # 归一化后冲突的说法（两个命令）
            Nlu({"version": 1, "commands": [
                {"id": "a", "label": "A", "say": ["息屏"], "actions": ["beep ok"]},
                {"id": "b", "label": "B", "say": ["息 屏"], "actions": ["beep err"]},
            ]})
        with self.assertRaises(ValueError):   # 占位符未声明参数
            Nlu({"version": 1, "commands": [
                {"id": "a", "label": "A", "say": ["音量"], "actions": ["volume.set music {n}"]},
            ]})
        # 同命令同动作的重复说法（归一化后相同）允许并去重
        nlu = Nlu({"version": 1, "commands": [
            {"id": "a", "label": "A", "say": ["息屏", "息屏。"], "actions": ["beep ok"]},
        ]})
        self.assertEqual(len(nlu._say_list), 1)

    def test_pattern_rejects_bad_clamp_in_table(self):
        # 表内 clamp=true：越界钳制并记录在 params
        r = self.hit("把音量调到999")
        self.assertEqual(r.params["n"], 100)
        r = self.hit("亮度调到0")
        self.assertEqual(r.actions, ["brightness.set 0"])


if __name__ == "__main__":
    unittest.main()
