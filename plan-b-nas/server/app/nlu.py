"""方案 B 规则 NLU（无 LLM）。

匹配顺序（对归一化文本）：
  1. patterns 槽位正则（整句匹配，允许前后礼貌词；命名组 → params 校验/钳制 → 填入 actions）  match="pattern"
  2. say 精确相等                                                                              match="exact"
  3. say 包含：整句包含某说法，长度 ≥ contains_min_len（默认 3，规避短词误伤），最长唯一优先       match="contains"
  4. say 模糊：说法长度 ≥ fuzzy_min_len（默认 4），编辑距离 ≤ fuzzy_max_dist（默认 1）            match="fuzzy"
  5. 都不中 → None（调用方回 nomatch no_rule）；并列歧义 → None（宁可不做，不可做错）

与方案 A 的命令表完全独立：本模块只消费 plan-b-nas/server/commands.json（B schema）。
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# 归一化后，整句模式匹配允许的礼貌前缀 / 语气后缀（仅对 patterns 生效）
_PAT_PRE = "(?:请|帮我|帮忙|麻烦|给我|那就)*"
_PAT_SUF = "(?:吧|啊|呀|呢|哦|嘛|哈)*"

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}

# 保留：ASCII 字母数字、%、以及 CJK 统一表意文字；其余（空白/标点/符号）全部去掉
_KEEP_RE = re.compile(r"[^0-9a-z%\u4e00-\u9fff]+")
# 同音匹配时允许忽略的句尾语气词（「息屏吧」「打开设置啊」）
_TAIL_PARTICLES = "吧啊呀呢哦嘛哈啦"

_PYPINYIN = None
_PYPINYIN_TRIED = False


def _syllables(text: str) -> Optional[Tuple[Tuple[str, ...], Tuple[Optional[int], ...]]]:
    """拼音拆分：返回 (无声调音节, 声调)；环境无 pypinyin 时返回 None（同音兜底自动关闭）。"""
    global _PYPINYIN, _PYPINYIN_TRIED
    if not _PYPINYIN_TRIED:
        _PYPINYIN_TRIED = True
        try:
            from pypinyin import Style, lazy_pinyin  # type: ignore
            _PYPINYIN = (lazy_pinyin, Style)
        except Exception:  # noqa: BLE001 - 可选依赖
            _PYPINYIN = None
    if _PYPINYIN is None:
        return None
    lazy_pinyin, Style = _PYPINYIN
    try:
        phones = tuple(str(s).lower() for s in lazy_pinyin(text, style=Style.NORMAL))
        raw = lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True)
        tones: List[Optional[int]] = []
        for s in raw:
            s = str(s)
            if len(s) >= 2 and s[-1] in "012345":
                tones.append(int(s[-1]))
            else:
                tones.append(None)
        if len(tones) != len(phones):
            tones = [None] * len(phones)
        return phones, tuple(tones)
    except Exception:  # noqa: BLE001
        return None


def normalize(text: str) -> str:
    """全半角统一（NFKC）、转小写、去空白与标点，只保留字母数字、% 与汉字。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", text).lower()
    return _KEEP_RE.sub("", s)


def parse_number(raw: Optional[str]) -> Optional[int]:
    """解析槽位数字：'30' → 30；'三十' → 30；'一百二十' → 120；'一半' → 50。失败返回 None。"""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if s == "一半":
        return 50
    if s.isdigit():
        return int(s)
    total, pending, last_unit = 0, None, 10 ** 9
    for ch in s:
        if ch in _CN_DIGITS:
            d = _CN_DIGITS[ch]
            if pending is not None and pending != 0:
                return None  # 两个非零数字连写（如「三四」「十百」）非法
            pending = d
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if unit >= last_unit:
                return None  # 单位必须严格递减（如「十百」「百百」非法）
            total += (pending if pending else 1) * unit
            pending = None
            last_unit = unit
        else:
            return None
    return total + (pending or 0)


def levenshtein(a: str, b: str, limit: int) -> Optional[int]:
    """编辑距离（插入/删除/替换），超过 limit 返回 None（带早停的滚动数组）。"""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if abs(la - lb) > limit:
        return None
    if la == 0:
        return lb if lb <= limit else None
    if lb == 0:
        return la if la <= limit else None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        row_min = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            cur[j] = v
            if v < row_min:
                row_min = v
        if row_min > limit:
            return None
        prev = cur
    d = prev[lb]
    return d if d <= limit else None


@dataclass
class SayEntry:
    raw: str
    text: str          # 归一化后
    cmd: str           # 所属命令 id
    actions: Tuple[str, ...]   # 生效动作（可能是 say 覆盖的）
    override: bool = False


@dataclass
class Command:
    id: str
    label: str
    cat: str
    cap: str
    risk: str
    actions: Tuple[str, ...]
    params: Dict[str, dict]
    patterns: Tuple[str, ...]
    says: List[SayEntry]
    note: str = ""
    compiled: Tuple[re.Pattern, ...] = ()


@dataclass
class NluResult:
    cmd: str
    label: str
    actions: List[str]
    risk: str
    score: float
    match: str                 # pattern / exact / contains / fuzzy
    params: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "cmd": self.cmd, "label": self.label, "dsl": list(self.actions),
            "risk": self.risk, "score": self.score, "match": self.match,
            "params": dict(self.params),
        }


def _placeholders(template: str) -> List[str]:
    """取出 action 模板里的 {name} 字段名（只支持简单标识符占位符）。"""
    out = []
    for m in re.finditer(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", template):
        out.append(m.group(1))
    return out


class Nlu:
    def __init__(
        self,
        data: dict,
        *,
        contains_min_len: int = 3,
        fuzzy_min_len: int = 4,
        fuzzy_max_dist: int = 1,
        homophone: bool = True,
    ):
        self.version = int(data.get("version", 1))
        self.apps: Dict[str, dict] = dict(data.get("apps") or {})
        self.wake: dict = dict(data.get("wake") or {})
        self.contains_min_len = int(contains_min_len)
        self.fuzzy_min_len = int(fuzzy_min_len)
        self.fuzzy_max_dist = int(fuzzy_max_dist)
        self.homophone = bool(homophone)

        raw_cmds = data.get("commands")
        if not isinstance(raw_cmds, list) or not raw_cmds:
            raise ValueError("commands.json: commands 必须是非空数组")

        self._commands: List[Command] = []
        self._by_id: Dict[str, Command] = {}
        self._exact: Dict[str, SayEntry] = {}
        self._say_list: List[SayEntry] = []

        for item in raw_cmds:
            cmd = self._load_command(item)
            if cmd.id in self._by_id:
                raise ValueError(f"commands.json: 命令 id 重复: {cmd.id}")
            self._commands.append(cmd)
            self._by_id[cmd.id] = cmd
            for e in cmd.says:
                prev = self._exact.get(e.text)
                if prev is not None:
                    if prev.cmd != e.cmd or prev.actions != e.actions:
                        raise ValueError(
                            f"commands.json: 说法归一化后冲突: {e.raw!r}（{e.cmd}）与 {prev.raw!r}（{prev.cmd}）"
                        )
                    continue  # 完全相同的重复项去重
                self._exact[e.text] = e
                self._say_list.append(e)

        # 同音兜底索引：(SayEntry, 无声调音节, 声调, 归一化长度)；仅 2 字及以上
        self._py: List[Tuple[SayEntry, Tuple[str, ...], Tuple[Optional[int], ...], int]] = []
        if self.homophone:
            for e in self._say_list:
                if len(e.text) < 2:
                    continue
                got = _syllables(e.text)
                if got and len(got[0]) == len(e.text):
                    self._py.append((e, got[0], got[1], len(e.text)))

        # 自适应提前端点白名单：精确唯一的说法，且不是任何更长说法的前缀
        # （如「关机」是「确认关机」的前缀，不允许提前收尾；「息屏」「打开设置」可以）
        keys = list(self._exact.keys())
        self._early_end = {
            t for t in keys
            if len(t) >= 2 and not any(o != t and o.startswith(t) for o in keys)
        }

    # ------------------------------------------------------------------ load
    def _load_command(self, item: dict) -> Command:
        cid = str(item["id"])
        actions = tuple(str(a) for a in (item.get("actions") or []))
        params = dict(item.get("params") or {})
        risk = str(item.get("risk", "safe"))
        if risk not in ("safe", "confirm"):
            raise ValueError(f"commands.json[{cid}]: risk 非法: {risk}")

        # actions 占位符 ⊆ params
        for a in actions:
            for name in _placeholders(a):
                if name not in params:
                    raise ValueError(f"commands.json[{cid}]: 动作 {a!r} 使用了未声明参数 {name!r}")
        # 每个 param 自查
        for name, spec in params.items():
            if not isinstance(spec, dict):
                raise ValueError(f"commands.json[{cid}]: params[{name}] 必须是对象")
            if "map" in spec:
                if "default" not in spec:
                    raise ValueError(f"commands.json[{cid}]: params[{name}] 为枚举映射时必须带 default")
            elif "min" not in spec and "max" not in spec and "default" not in spec:
                raise ValueError(f"commands.json[{cid}]: params[{name}] 缺少数值范围或 default")

        patterns = tuple(str(p) for p in (item.get("patterns") or []))
        compiled = []
        for p in patterns:
            rx = re.compile(rf"^{_PAT_PRE}(?:{p}){_PAT_SUF}$")
            names = set(rx.groupindex.keys())
            extra = names - set(params.keys())
            if extra:
                raise ValueError(f"commands.json[{cid}]: 正则 {p!r} 的命名组 {sorted(extra)} 未在 params 中声明")
            compiled.append(rx)

        says: List[SayEntry] = []
        for s in item.get("say") or []:
            if isinstance(s, str):
                raw, eff, override = s, actions, False
            elif isinstance(s, dict):
                raw = str(s["text"])
                eff = tuple(str(a) for a in s["actions"]) if "actions" in s else actions
                override = "actions" in s
            else:
                raise ValueError(f"commands.json[{cid}]: say 项非法: {s!r}")
            text = normalize(raw)
            if not text:
                raise ValueError(f"commands.json[{cid}]: say 项归一化后为空: {raw!r}")
            says.append(SayEntry(raw=raw, text=text, cmd=cid, actions=eff, override=override))

        return Command(
            id=cid,
            label=str(item.get("label", cid)),
            cat=str(item.get("cat", "")),
            cap=str(item.get("cap", "base")),
            risk=risk,
            actions=actions,
            params=params,
            patterns=patterns,
            says=says,
            note=str(item.get("note", "")),
            compiled=tuple(compiled),
        )

    @classmethod
    def from_file(cls, path: str, **kw) -> "Nlu":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(data, **kw)

    # ------------------------------------------------------------- accessors
    @property
    def commands(self) -> Sequence[Command]:
        return tuple(self._commands)

    def stats(self) -> dict:
        return {
            "cmds": len(self._commands),
            "says": len(self._say_list),
            "patterns": sum(len(c.patterns) for c in self._commands),
        }

    def can_early_end(self, text: str) -> bool:
        """流式文本是否已是「精确唯一且非其他说法前缀」的说法（供自适应提前端点，省尾静音等待）。"""
        norm = normalize(text or "")
        return bool(norm) and norm in self._early_end

    def _match_homophone(self, norm: str) -> Tuple[Optional[NluResult], bool]:
        """同音兜底（仅在 pypinyin 可用时生效）；返回 (结果, 是否已决断)。

        - 去掉句尾语气词（吧/啊/呀…）后，与某说法音节数相同、无声调拼音逐音节完全一致 → 命中（score 0.93）；
        - 仅当说法 ≥4 字时允许「逐音节拼音总编辑距离 ≤1」的近音（score 0.86）；
        - 2–3 字短词只认完全同音（不放开近音，避免「音量解」在「音量加 / 音量减」之间误配）；
        - 最佳候选跨不同命令并列 → 歧义，判未命中（decided=True, result=None），不落入后续模糊。
        """
        if not self._py:
            return None, False
        variants: List[str] = []
        t = norm
        while len(t) > 1 and t[-1] in _TAIL_PARTICLES:
            t = t[:-1]
        if t != norm:
            variants.append(t)
        variants.append(norm)

        best_key = None
        group: List[SayEntry] = []
        best_score = 0.0
        for txt in variants:
            got = _syllables(txt)
            if not got:
                continue
            inp, inp_tones = got
            n = len(inp)
            for e, syl, tones, ln in self._py:
                if len(syl) != n:
                    continue
                tone_diff = tones != inp_tones
                if syl == inp:
                    if tone_diff:
                        q, sc = 1, 0.90          # 同音不同调
                    else:
                        q, sc = 0, 0.93          # 完全同音
                elif ln >= 3 and not tone_diff:
                    # 近音：声调一致、逐音节拼音编辑距离合计 ≤2（3 字短词保守处理）
                    d, ok = 0, True
                    for a, b in zip(inp, syl):
                        dd = levenshtein(a, b, 2)
                        if dd is None:
                            ok = False
                            break
                        d += dd
                    if not ok or d > 2:
                        continue
                    q, sc = 2 + d, (0.86 if d <= 1 else 0.83)
                else:
                    continue
                key = (q, -ln)
                if best_key is None or key < best_key:
                    best_key, group, best_score = key, [e], sc
                elif key == best_key:
                    group.append(e)
            if group:
                break
        if not group:
            return None, False
        if len({(e.cmd, e.actions) for e in group}) > 1:
            return None, True
        return self._result(group[0], best_score, "homophone"), True

    # ---------------------------------------------------------------- resolve
    def _resolve(self, cmd: Command, groups: Optional[dict]) -> Optional[Dict[str, int]]:
        vals: Dict[str, int] = {}
        groups = groups or {}
        for name, spec in cmd.params.items():
            raw = groups.get(name) if name in groups else None
            if "map" in spec:
                mapping = spec["map"]
                if raw is not None and raw in mapping:
                    vals[name] = int(mapping[raw])
                elif raw is None or raw == "":
                    if "default" in spec:
                        vals[name] = int(spec["default"])
                    else:
                        return None
                else:
                    return None
            else:
                if raw is None or raw == "":
                    if "default" in spec:
                        vals[name] = int(spec["default"])
                        continue
                    return None
                v = parse_number(raw)
                if v is None:
                    return None
                lo, hi = spec.get("min"), spec.get("max")
                if lo is not None and v < lo:
                    if spec.get("clamp"):
                        v = int(lo)
                    else:
                        return None
                if hi is not None and v > hi:
                    if spec.get("clamp"):
                        v = int(hi)
                    else:
                        return None
                vals[name] = int(v)
        return vals

    @staticmethod
    def _fill(actions: Sequence[str], vals: Dict[str, int]) -> List[str]:
        if not vals:
            return list(actions)
        out = []
        for a in actions:
            try:
                out.append(a.format(**vals))
            except (KeyError, IndexError, ValueError):
                out.append(a)
        return out

    def _result(self, entry: SayEntry, score: float, match: str) -> Optional[NluResult]:
        cmd = self._by_id[entry.cmd]
        vals = self._resolve(cmd, None)
        if vals is None:
            vals = {}
        return NluResult(
            cmd=cmd.id,
            label=cmd.label,
            actions=self._fill(entry.actions, vals),
            risk=cmd.risk,
            score=round(float(score), 3),
            match=match,
            params=vals,
        )

    # ------------------------------------------------------------------ match
    def match(self, text: str) -> Optional[NluResult]:
        norm = normalize(text or "")
        if not norm:
            return None

        # 1) 槽位模式（整句）
        for cmd in self._commands:
            for rx in cmd.compiled:
                m = rx.match(norm)
                if not m:
                    continue
                vals = self._resolve(cmd, m.groupdict())
                if vals is None:
                    continue  # 槽位解析/越界失败（clamp=false）→ 继续找其他规则
                return NluResult(
                    cmd=cmd.id,
                    label=cmd.label,
                    actions=self._fill(cmd.actions, vals),
                    risk=cmd.risk,
                    score=1.0,
                    match="pattern",
                    params=vals,
                )

        # 2) 精确
        e = self._exact.get(norm)
        if e is not None:
            return self._result(e, 1.0, "exact")

        # 3) 包含（最长唯一；短说法仅精确）
        n = len(norm)
        best_len = 0
        top: List[SayEntry] = []
        for e in self._say_list:
            L = len(e.text)
            if L < self.contains_min_len or L < best_len:
                continue
            if e.text in norm:
                if L > best_len:
                    best_len, top = L, [e]
                elif L == best_len:
                    top.append(e)
        if top:
            if len({(e.cmd, e.actions) for e in top}) > 1:
                return None  # 并列歧义 → 宁可不做
            return self._result(top[0], min(1.0, best_len / n), "contains")

        # 3.5) 同音兜底（拼音完全一致；≥4 字允许 1 处近音）
        hres, decided = self._match_homophone(norm)
        if decided:
            return hres

        # 4) 模糊（≥ fuzzy_min_len 字，编辑距离 ≤ fuzzy_max_dist）
        best_key = None
        group: List[SayEntry] = []
        for e in self._say_list:
            L = len(e.text)
            if L < self.fuzzy_min_len or abs(L - n) > self.fuzzy_max_dist:
                continue
            d = levenshtein(norm, e.text, self.fuzzy_max_dist)
            if d is None or d == 0:
                continue
            key = (d, -L)
            if best_key is None or key < best_key:
                best_key, group = key, [e]
            elif key == best_key:
                group.append(e)
        if group:
            # 同一 (命令, 动作) 的多条近似说法不算歧义（如「把屏幕关掉 / 把屏幕关了」）
            if len({(e.cmd, e.actions) for e in group}) > 1:
                return None
            best_entry = group[0]
            d = best_key[0]  # type: ignore[index]
            score = 1.0 - d / max(len(best_entry.text), n)
            return self._result(best_entry, score, "fuzzy")

        return None


if __name__ == "__main__":  # 手工调试：python -m app.nlu "把音量调到三十"
    import sys

    here = __file__.rsplit("app", 1)[0]
    nlu = Nlu.from_file(sys.argv[2] if len(sys.argv) > 2 else here + "commands.json")
    for line in (sys.argv[1:] or ["息屏"]):
        r = nlu.match(line)
        print(line, "->", r.to_dict() if r else None)
