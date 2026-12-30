# 第三方组件、开源许可与鸣谢

本项目（龙猫语音助手 / longmaoyuyin）原创部分以 **MIT + NO CLAUDE License 1.0（MITNC-1.0）** 发布，许可证全文见仓库根目录 [`LICENSE`](LICENSE)。第三方组件、模型与工具仍遵循各自上游许可，在本文件逐项列明。

## 0. 开源鸣谢

本项目使用了以下开源项目、模型与工具，在此向原作者和贡献者致谢：

- **语音识别与推理**：k2-fsa / icefall / **sherpa-onnx**（关键词检测 KWS、流式 ASR、离线识别适配）；Microsoft **ONNX Runtime**；**SenseVoice**（FunAudioLLM，第二遍重识别模型）；pkufool 在 ModelScope 发布的 KWS zipformer 模型；HuggingFace `csukuangfj` 发布的 sherpa-onnx 模型。
- **Android 基础库**：JetBrains **Kotlin**（kotlin-stdlib 1.7.22）；`com.bihe0832.android:lib-sherpa-onnx`（sherpa-onnx 官方 Android AAR 重打包）。
- **服务端依赖**：**sherpa-onnx** Python 包、**NumPy**、**pypinyin**。
- **界面素材**：**Kenney Interface Sounds**（CC0 1.0）。
- **打包工具**：飞牛 fnOS 官方 `fnpack`（未随仓库分发）。

## 1. 随仓库 / 应用分发的第三方组件

| 组件 | 版本 / 来源 | 许可证 | 位置与说明 |
|---|---|---|---|
| sherpa-onnx Android AAR（`classes.jar` + `libsherpa-onnx-jni.so`） | `com.bihe0832.android:lib-sherpa-onnx:6.25.21`（Maven Central 上的官方重打包） | Apache-2.0 | `plan-a-ondevice/third_party/maven/aar/classes.jar`、`plan-a-ondevice/libs/armeabi-v7a/libsherpa-onnx-jni.so`；未修改 |
| ONNX Runtime Android（`libonnxruntime.so`） | `com.microsoft.onnxruntime:onnxruntime-android:1.17.1` | MIT | `plan-a-ondevice/third_party/maven/ort/jni/armeabi-v7a/libonnxruntime.so`；未修改 |
| Kotlin Standard Library | `org.jetbrains.kotlin:kotlin-stdlib:1.7.22`、`kotlin-stdlib-jdk8:1.7.22` | Apache-2.0 | `plan-a-ondevice/third_party/maven/libs/`；未修改 |
| 唤醒词 KWS 模型 | `sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01`（int8；ModelScope `pkufool/...`） | Apache-2.0 | `plan-a-ondevice/assets/model/`；模型卡见上游 |
| Kenney Interface Sounds | <https://kenney.nl/assets/interface-sounds>（CC0 1.0） | CC0-1.0 | 提示音 PCM 由源 wav 裁剪/重采样而来，许可见 `plan-a-ondevice/assets/sfx/LICENSE-Kenney-Interface-Sounds.txt`；`err.pcm` 为自合成音 |

## 2. 未随仓库分发、需自行获取的第三方组件与模型

| 组件 | 来源 | 许可证 | 说明 |
|---|---|---|---|
| 流式 ASR 模型 `sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20`（int8） | k2-fsa/sherpa-onnx Releases / HuggingFace `csukuangfj/...` | Apache-2.0 | 放 `plan-b-nas/server/models/streaming-zipformer/`，见 `plan-b-nas/server/models/README.md` |
| 两遍识别模型 `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17`（int8） | k2-fsa/sherpa-onnx Releases / HuggingFace | 以 FunAudioLLM/SenseVoice 上游模型卡为准 | 放 `plan-b-nas/server/models/sense-voice/` |
| fnOS `fnpack`（`bin/fnpack.exe`） | 飞牛 fnOS 官方打包工具 1.2.3 | 以 fnOS 官方说明为准 | 自行放到 `plan-b-nas/packaging/fnos/bin/` 后用于打 fpk |
| Docker 基础镜像 | `python:3.11-slim`（Docker Hub） | PSF 及各组件许可 | 构建服务端镜像时拉取 |

## 3. Python 服务端依赖（`plan-b-nas/server/requirements.txt`）

| 组件 | 版本 | 许可证 |
|---|---|---|
| sherpa-onnx | 2.0.4 | Apache-2.0 |
| numpy | >=1.26 | BSD-3-Clause |
| pypinyin | >=0.50 | MIT |

## 4. 说明

- 本仓库为个人自用硬件上的实验 / 研究工程；第三方组件的完整许可原文请以上游仓库与发布页为准。
- 自行下载的模型权重与二进制遵循其上游许可；本仓库的 MITNC-1.0 仅覆盖本项目原创部分。
