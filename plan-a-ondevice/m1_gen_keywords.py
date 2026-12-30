#!/usr/bin/env python
"""由 assets/commands.json 生成词表：先出 assets/keywords_raw_v23.txt（中文说法 + 权重/阈值 + @id），
再 text2token + 多音字修正 + 别名标记，写 assets/keywords.txt。

v2.3：说法源头改为 commands.json（单一数据源）：新增/修改命令只需改 commands.json，
      `python m1_gen_keywords.py && bash build.sh` 即可，无需再手改 raw 文本。
v1.9 起：唤醒词「龙猫龙猫」权重 4.0 / 阈值 0.03（其余命令词 1.6 / 0.14）；束宽由 KwsEngine 设 10。
- text2token 把「调」读成 diào，口语里「调大音量 / 调亮一点」读 tiáo，这里手工改回；
- 每个关键词的 @phrase 写成 `id__中文说法`（如 @play_pause__暂停），命中日志里能直接看到
  命中的是哪个说法，方便排查误触发/串词（KwsEngine 按 "__" 切出 id）。

用法: python m1_gen_keywords.py
说明: v2.6 起直接调用 sherpa_onnx.text2token（venv 的 sherpa-onnx-cli.exe 本机静默退出 1）。
"""
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
CMD = os.path.join(HERE, "assets", "commands.json")
RAW = os.path.join(HERE, "assets", "keywords_raw_v23.txt")
OUT = os.path.join(HERE, "assets", "keywords.txt")
TOK = os.path.join(HERE, "assets", "model", "tokens.txt")
TMP = os.path.join(HERE, "assets", "keywords_v15.txt")

# text2token 把「调」读成 diào，口语里「调大音量 / 调亮一点」读 tiáo，这里手工改回
FIX = [("d iào d à", "t iáo d à"), ("d iào x iǎo", "t iáo x iǎo"),
       ("d iào l iàng", "t iáo l iàng"), ("d iào àn", "t iáo àn")]


def raw_lines(j):
    d = j.get("defaults", {})
    w = j["wake"]
    out = []
    for s in w.get("say", []):
        out.append("%s :%s #%s @%s" % (s, w.get("weight", 4.0), w.get("threshold", 0.03), w["id"]))
    for c in j["commands"]:
        wt = c.get("weight", d.get("weight", 1.6))
        th = c.get("threshold", d.get("threshold", 0.14))
        for s in c.get("say", []):
            out.append("%s :%s #%s @%s" % (s, wt, th, c["id"]))
    return out


def tokenize_cli(raw_path, tmp_path, tok_path):
    """等价于 `sherpa-onnx-cli text2token --tokens-type ppinyin`：
    每行取非 : # @ 开头的字段作为文本，编码成 ppinyin token，再把 : # @ 附加字段拼回行尾。
    （v2.6 起改为直接调用 sherpa_onnx.text2token：venv 里的 sherpa-onnx-cli.exe 在本机静默退出 1。）"""
    import sherpa_onnx
    texts, extras = [], []
    for line in io.open(raw_path, encoding="utf-8"):
        toks = line.strip().split()
        if not toks:
            continue
        ex, tx = [], []
        for t in toks:
            if t[0] in ":#@":
                ex.append(t)
            else:
                tx.append(t)
        texts.append(" ".join(tx))
        extras.append(ex)
    enc = sherpa_onnx.text2token(texts, tokens=tok_path, tokens_type="ppinyin")
    assert len(enc) == len(texts), (len(enc), len(texts))
    with io.open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        for i, row in enumerate(enc):
            f.write(" ".join(list(row) + extras[i]) + "\n")


def main():
    j = json.load(io.open(CMD, encoding="utf-8"))
    lines = raw_lines(j)
    io.open(RAW, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    tokenize_cli(RAW, TMP, TOK)
    raw_lines_2 = [l.strip() for l in io.open(RAW, encoding="utf-8") if l.strip()]
    tok_lines = [l.strip() for l in io.open(TMP, encoding="utf-8") if l.strip()]
    assert len(raw_lines_2) == len(tok_lines), (len(raw_lines_2), len(tok_lines))
    out = []
    for rl, tl in zip(raw_lines_2, tok_lines):
        phrase = rl.split()[0]
        words = tl.split()
        hit = False
        for i, w in enumerate(words):
            if w.startswith("@"):
                words[i] = "@" + w[1:] + "__" + phrase
                hit = True
        assert hit, tl
        out.append(" ".join(words))
    s = "\n".join(out) + "\n"
    for a, b in FIX:
        if a in s:
            s = s.replace(a, b)
    io.open(OUT, "w", encoding="utf-8", newline="\n").write(s)
    print("wrote", RAW, len(lines), "lines;", OUT, len(out), "lines")


if __name__ == "__main__":
    main()
