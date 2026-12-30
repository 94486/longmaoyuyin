# models/ —— NAS 侧识别模型（不进镜像、不进版本库）

`asr.kind=sherpa` 时从 `config.json` 的 `asr.model_dir` / `asr.rescore.model_dir` 读取。目录里放**解压后的模型文件**（不需要保留 tar.bz2）。

## 1. 流式 ASR（第一遍，必需）→ `models/streaming-zipformer/`

需要 4 类文件（`app/asr.py` 用通配符挑选，多文件时优先文件名含 `int8` 的）：

```
models/streaming-zipformer/
├── tokens.txt
├── encoder-*.onnx      （推荐 int8）
├── decoder-*.onnx
└── joiner-*.onnx
```

候选（B 独立选型，P1 用 B 自建整句语料 A/B 后定稿）：

| 候选 | 说明 |
|---|---|
| `sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`（int8） | 中英双语流式 zipformer，通用基线 |
| `sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23`（int8） | 体积小（约 15–20 MB），启动快，适合先跑通 |
| `sherpa-onnx-streaming-paraformer-bilingual-zh-en` | 非自回归，尾块快 |

下载途径：`k2-fsa/sherpa-onnx` 的 GitHub Releases（`asr-models` 标签下的 `.tar.bz2`）或其在 ModelScope 的镜像；NAS 不能直连外网时，在能联网的机器上下载解压后拷进 `models/`。

## 2. 两遍识别的第二遍（可选，`asr.rescore.enabled=true`）→ `models/sense-voice/`

```
models/sense-voice/
├── tokens.txt
└── model.int8.onnx     （SenseVoice-small，约 230 MB）
```

`asr.rescore.kind` 可选 `sense_voice`（默认，CPU 快、中文短句准）或 `paraformer`（放 `model*.onnx` + `tokens.txt`）。
第二遍仅在端点后对整段会话音频（≤20 s）重识别，耗时记在 `final.lat.asr`；失败或为空时自动回退第一遍文本。

## 3. 端侧唤醒模型不在本目录

「龙猫龙猫」唤醒 KWS 在叮当 B App 内（`plan-b-nas/client/assets/`），NAS 只接收 `wake` 之后的音频，待机零上行。

## 4. 没有模型也能先验证链路

`config.json` 里 `asr.kind=mock`（默认）不需要任何模型：服务端按音频时长把 `mock_text`（默认「息屏」）逐字吐为 partial，端点后交给同一套 NLU 出 final。用于 P0 链路与协议联调；`tests/` 全部单测/集成测试也基于 mock。

## 5. 当前已放置（2026-12-30）

两个目录均已按上面的结构补齐并校验 SHA256（来源：HuggingFace `csukuangfj/...`，经 `hf-mirror.com` 下载）：

| 目录 | 文件 | 大小(B) | SHA256 |
|---|---|---|---|
| `streaming-zipformer/`（`sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`，Apache-2.0，int8） | `encoder-epoch-99-avg-1.int8.onnx` | 181,895,032 | `8fa764187a261844f859d7143ebaa563af5d10adfece4c18a8f414c88cba2a9b` |
| | `decoder-epoch-99-avg-1.int8.onnx` | 13,091,040 | `1a70c593d71e53f023f5f55b0b4cfff5055abb786ee3992e5f63dc2e273cc4fa` |
| | `joiner-epoch-99-avg-1.int8.onnx` | 3,228,404 | `1ed689c5ed19dbaa725d9d191bb4822b5f4855a39e1ffd28cbc1f340d25b2ee0` |
| | `tokens.txt` | 56,317 | `a8e0e4ec53810e433789b54a5c0134a7eaa2ffca595a6334d54c00da858841d3` |
| `sense-voice/`（`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`，int8） | `model.int8.onnx` | 239,233,841 | `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51` |
| | `tokens.txt` | 315,894 | `f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc` |

- 仅放 int8 三件套 + `tokens.txt`（`_pick_file` 优先 `int8`；未放 fp32 与 `test_wavs/`）。
- 已用 sherpa-onnx 2.0.4 实测 `app/asr.py` 的两个适配器：`SherpaStreamingRecognizer`（流式首遍）与 `SherpaOfflineRescorer(kind=sense_voice)`（第二遍）均能加载并出文本（官方 `test_wavs` 实测）。
- 备选 `sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23`（int8 约 25 MB）未放；P1 A/B 需要时再下载到独立目录并改 `asr.model_dir`。
- 2026-12-30 服务端级实测：`config.json`（sherpa + rescore）启动加载约 13.5 s；`sim_client.py --wav` 真实录音端到端 `final` 正常；对 A 的 `m0_audio/tts_noise10` 标称电平（p0）13 条有样本命令 × 4 音色共 52 条：首遍流式 NLU 命中 24/52，第二遍 SenseVoice 重识别后 41/52（79%，重识别 P50 142 ms / P95 172 ms）。未命中 11 条均为 2–3 字短命令的同音误识（息屏→西平、暗一点→爱一点/按一点、音量减→音量解/经谅解），属 NLU 短词拼音模糊可补强项，与模型加载无关。
