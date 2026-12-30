# client/assets/model —— 端侧唤醒 KWS 模型（B 基线候选，待 P0/P1 标定）

「龙猫龙猫」唤醒 KWS 的基线候选①：`sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01`（int8，Apache-2.0，来源 ModelScope `pkufool/...`；与 A 同源的基础模型，B 独立管理、独立标定）。

```
client/assets/model/
├── encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx   4,807,159 B  MD5 e4213dc2f3d508dc5ba4a724a4c3f2e7
├── decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx     181,025 B  MD5 f1f41d6a222b22a70268d32d0366158d
├── joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx       65,208 B  MD5 0993470a98cc17fc9fc117a0c95cddb9
├── tokens.txt                                              1,627 B  MD5 1bc455adb0fbffca81051fa81eae7502
└── keywords.txt                                          仅唤醒词「龙猫龙猫」
```

- 词表未写 `:score #threshold`，使用 sherpa-onnx 默认分/阈值；权重、阈值、束宽由 B 自行标定（不沿用 A 的 4.0 / 0.03）。
- 兜底 6 条本地兜底词（P3）暂未加入。
- 已用 sherpa-onnx 2.0.4 `KeywordSpotter` 实测：可加载，干净唤醒样本命中 `wake__龙猫龙猫`。
- 若 P1 选型改用 openWakeWord / Porcupine，本目录整体替换即可。