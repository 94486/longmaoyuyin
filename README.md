# 龙猫语音助手 · 双方案并行开发仓库

叮当设备（`SN-DEMO-0001`：Android 8.1 / MT8167 / 1 GB RAM / 32 位 armeabi-v7a / 已 root / 无锁屏 / Wi-Fi 2.4G）上的语音控制项目，现按两套**互相独立**的方案并行推进：共用同一台设备与同一套命令语义，但**不共用 APP、不共用进程**，可分别安装、分别构建、分别演进。

## 两套方案一览

| 维度 | 方案 A：端侧全离线 | 方案 B：NAS 识别 + 端侧执行 |
|---|---|---|
| 一句话 | 唤醒、识别、执行全部在叮当本地完成 | 端侧只做唤醒门控与执行，识别与理解放在局域网 x86 NAS |
| 唤醒词「龙猫龙猫」 | 端侧 sherpa KWS | 端侧 sherpa KWS（仅作门控，待机音频不上传） |
| 指令识别 | 端侧固定词表 KWS（16 条命令 / 53 条词条） | NAS 流式 ASR（支持整句）+ 规则 NLU（**不用 LLM**）；**B 自有指令集**（草案约 20 条，含参数化命令，不限于 A） |
| 模型与参数 | sherpa KWS（int8），weight 4.0 / thr 0.03 等均在 A 内标定 | **B 独立选型**：流式 zipformer / paraformer、可选两遍识别（SenseVoice / FunASR）、KWS 候选（sherpa KWS / openWakeWord / Porcupine）；参数在 B 内重标 |
| 执行 | 端侧 `CommandExecutor`（A 的 DSL + 能力分级） | 端侧 B 执行器执行 NAS 下发的 **B 自有 DSL**（含参数化动词；能力分级降级思路相同） |
| 网络依赖 | 无（完全离线） | 2.4G Wi-Fi 连到 NAS；断线时回落本地兜底（P3） |
| 包名 | `com.local.dingvoice`（龙猫语音助手） | `com.local.dingvoice.nas`（龙猫语音助手 · NAS 版） |
| 服务端 | 无 | `plan-b-nas/server/`（Python + sherpa-onnx，Docker，x86_64） |
| 尾音→动作延迟 | 约 0.2–0.5 s（v2.4 50 ms 帧再省 ~25 ms 缓冲等待） | 规则型约 0.4–1.0 s（v2.4 服务端实测说完→final ≈0.45 s + 端侧执行；目标 P50 ≤ 0.8 s） |
| 新增说法 | 改 `commands.json` → 重生成词表 → 重打包 APK | 改 NAS 的 B 版 `commands.json`（支持 `patterns` 槽位），端侧无需重装 |
| 当前状态 | **v2.8 已交付并装机运行**（失败音改柔和下行双音 + 主界面视觉改版；v2.6 词表修复「播放音乐」→ Dsub2000；v2.7 作者署名；KWS 增益保持 +3 dB；待用户看新版界面/听新失败音） | **b0.4 服务端：真实模型验证 + 优化 v1 + 通信加固 + L1 管理页 + 原厂借鉴协议扩展（`wake.ww` oneshot 裁剪 / `partial{wake:true}` 预反馈 / `diag` 诊断上报）；60 项测试全过；端侧 B App 未开始** |
| 详细方案 | [`docs/scheme-a-ondevice.md`](docs/scheme-a-ondevice.md) | [`docs/scheme-b-nas.md`](docs/scheme-b-nas.md) |

方案 B 的已定边界：NAS 为 x86；叮当走 Wi-Fi 2.4G；不做知识问答 / LLM；唤醒词放端侧且定为「龙猫龙猫」；B 为独立包、独立签名，与 A 可同机并存；**B 的模型选型、指令集、DSL、命令表全部独立设计，不复制也不受限于 A，两套方案后续可各自独立演进**；指令集先沿用 B 草案（21 条）；采用两遍识别且端侧在收到端点信号 `partial{ep:true}` 时先给「听到了」反馈；不做语音回复（TTS）。

## 目录结构

```
longmaoyuyin/
├── README.md                          ← 本文件：两套方案总览与目录导航
├── LICENSE                            ← MITNC-1.0（MIT + NO CLAUDE）
├── THIRD_PARTY_NOTICES.md             ← 第三方组件与许可说明
├── docs/
│   ├── original-voice-analysis.md     ← 原厂 TVS + 思必驰前端只读分析与借鉴点（§6 落地对照）
│   ├── scheme-a-ondevice.md           ← 方案 A 说明书（定位 / 链路 / 模块 / 参数 / 限制；v2.8）
│   └── scheme-b-nas.md                ← 方案 B 说明书（架构 / 端侧 / 服务端 / 时延 / 阶段 / 风险；b0.4）
├── plan-a-ondevice/                   ← 方案 A 全部工程（v2.8 源码 / 资源 / 评测脚本）
│   ├── README.md                      ← A 详细文档（能力 / 演进 / 构建 / 安装）
│   ├── dev_guide.md                   ← A 二次开发与移植指南
│   ├── model_eval.md                  ← A 模型 / 词表 / 前级评测
│   ├── PLAN.md                        ← A 早期开发计划（历史存档）
│   ├── build.sh                       ← A 构建脚本（无 Gradle）
│   ├── AndroidManifest.xml / res/ / src/ / assets/ / libs/ / third_party/
│   ├── m0_*.py m1_*.py m2_*.py m3_*.py m4_*.py   ← A 离线评测与词表生成脚本
│   └── （dev_test/、m0_audio/、model_dl/、out/、*.apk、dv.jks、.venv/ 等本地测试/构建产物不入库，见 .gitignore）
└── plan-b-nas/                        ← 方案 B（服务端 b0.4 已实现并验证，含 L1 管理页与协议扩展；端侧 App 待做）
    ├── README.md                      ← B 工程目录说明与实施状态
    ├── protocol/protocol-v1.md        ← B 端↔NAS 协议 v1（帧 / 消息 / 时序 / 错误码）
    ├── server/                        ← NAS 服务端（app/、commands.json、tests/、BENCH.md、Dockerfile、docker-compose.yml）
    ├── packaging/fnos/                ← Docker 镜像 / fnOS fpk 打包脚本与模板
    └── client/                        ← 叮当端 B App（规划 README；待实现）
```

## 文档索引

| 文档 | 内容 |
|---|---|
| [`docs/scheme-a-ondevice.md`](docs/scheme-a-ondevice.md) | 方案 A 一页说明书：边界、链路、模块、命令与能力、关键参数、限制与路线 |
| [`plan-a-ondevice/README.md`](plan-a-ondevice/README.md) | 方案 A 详细文档：v1.0→v2.3 演进、全部能力、广播入口、构建/安装/测试 |
| [`plan-a-ondevice/dev_guide.md`](plan-a-ondevice/dev_guide.md) | 方案 A 二次开发与移植（commands.json 字段、DSL 动作表、能力分级、新设备移植 8 步） |
| [`plan-a-ondevice/model_eval.md`](plan-a-ondevice/model_eval.md) | 方案 A 模型与词表评测（含 §16 远场前级 AGC 优化） |
| [`docs/scheme-b-nas.md`](docs/scheme-b-nas.md) | 方案 B 说明书：架构、端侧 App、NAS 服务端、2.4G Wi-Fi 注意点、时延预算、实施阶段与验收 |
| [`plan-b-nas/protocol/protocol-v1.md`](plan-b-nas/protocol/protocol-v1.md) | 方案 B 协议 v1：TCP 帧格式、消息定义、会话时序、错误码、示例 |
| [`plan-b-nas/README.md`](plan-b-nas/README.md) | 方案 B 工程目录与实施状态 |

## 两方案边界与设计参考

两套方案**并行、独立**：除同一台设备、工程流程与红线外，模型、指令集、DSL、协议、命令表均各自设计，后续可完全独立演进（B 不必向 A 对齐）。

- **共用（仅物理与流程）**：设备与麦克风；设备红线；装机与只读日志采集流程；能力分级（`base` / `perm:WRITE_SETTINGS` / `admin` / `root`）与提示音风格仅作参考。
- **不共用（各自独立）**：APK / 包名 / 签名；模型与参数（唤醒 KWS、ASR、端点、阈值）；指令集与 `commands.json`；DSL 动词集；协议；服务端。
- **方案 A 自有约定**（仅供 A）：`plan-a-ondevice/assets/commands.json`（16 条命令 / 52 条说法 + 唤醒词，共 53 词条；字段 `id / label / cat / say / actions / cap / risk`）；A 的 DSL 动词（`media.key`、`volume.delta|set`、`brightness.delta|set`、`app.launch`、`home`、`screen.off|wake`、`power.shutdown|reboot`、`beep`、`listen`、`shell`）；广播 `com.local.dingvoice.CMD`。详见 `docs/scheme-a-ondevice.md`。
- **方案 B 自有约定**（B 独立设计，已落地 `server/`）：`plan-b-nas/server/commands.json`（21 条命令 / 225 条说法 / 7 条槽位正则；`patterns` 槽位 + `params` 范围/枚举 + `say` 动作覆盖，见 `docs/scheme-b-nas.md` §5.3）；B 的 DSL 含参数化动词（`volume.set`、`volume.mute`、`brightness.set`、`back`、`cancel`、`wait`、`keyevent` 等，见 §5.2；`reboot` 暂不启用）；协议为 TCP 8765 的 B 协议 v1（`plan-b-nas/protocol/protocol-v1.md`），与 A 的广播接口无关；确认词为通用 `confirm_yes`；背景与决策见 `docs/scheme-b-nas.md` D1–D11。
- **设计参考而非继承**：A 的字段结构、DSL 解释器思路、v1.6 短词误伤教训、v2.3 引导卡对 B 只是参考，B 可按 ASR 特点重新设计。
- **工具链**（两方案共用环境，不复制进仓库）：Android 8.1 SDK 的 aapt/javac/dx/zipalign/apksigner + JDK 17 放在工程 `.tools/` 目录（可用 `DV_TOOLS` 环境变量覆盖）；adb 使用系统 Android SDK 自带工具即可。
- **设备红线**：未经用户同意，不在真机主动升音量、放音或改动可感知状态；安装、只读日志、以 root 拉起服务属于默认许可。

## 快速开始

- **方案 A**：`cd plan-a-ondevice && bash build.sh` → 产出 `app.apk`（约 19.6 MB）；安装与验证见 `plan-a-ondevice/README.md`。
- **方案 B**：读 [`docs/scheme-b-nas.md`](docs/scheme-b-nas.md) 与 [`plan-b-nas/protocol/protocol-v1.md`](plan-b-nas/protocol/protocol-v1.md)；服务端运行与自测见 [`plan-b-nas/server/README.md`](plan-b-nas/server/README.md)（`cp config.example.json config.json` → `python -m app.main --config config.json`；60 项测试：`python -m unittest discover -s tests -v`；稳定性压测 `python tests/net_stability.py`；两遍基准与通信加固记录见 `plan-b-nas/server/BENCH.md`；管理页 `http://<nas-ip>:8767/`（`admin.password`）。端侧 B App 尚未开始，设计见 [`plan-b-nas/client/README.md`](plan-b-nas/client/README.md)。

## 变更记录

- 2026-12-30：仓库按双方案重组——原 `dingvoice/`（A 方案 v2.3）整体移入 `plan-a-ondevice/`；新增 `docs/`（两套方案说明书）、`plan-b-nas/`（协议 v1 与 B 工程骨架）；根 `README.md` 改为双方案总览。
- 2026-12-30（续）：明确 **B 与 A 解耦**——B 的模型选型、指令集、DSL、命令表全部独立设计，不复制、不受限 A；补充 B 指令集草案（约 20 条，含参数化命令）、B 自有 DSL 动词集、`patterns` 槽位 schema 与模型候选（流式 zipformer/paraformer、两遍识别 SenseVoice/FunASR、KWS 候选、TTS 候选）；确认词改为通用 `confirm_yes`。
- 2026-12-30（三）：B 方案决策 D8–D11 定稿（唤醒词「龙猫龙猫」；指令集沿用草案；采用两遍识别 + 端侧先反馈 `partial{ep:true}`；不做 TTS）。**B 服务端 b0.1 落地**（`plan-b-nas/server/`）：协议接入/鉴权/心跳/会话状态机/能量端点/两遍识别适配器/规则 NLU（21 命令 225 说法 7 槽位）/health/JSONL 日志/mock 与 sherpa 识别器/Docker；`tests/` 45 项全过，`sim_client` 与 `soak_heartbeat` 本地验证通过；协议文档补充 `partial.ep` 等字段，方案文档同步进度（P0 服务端完成，端侧 B App 待做）；真实 sherpa 模型待在 NAS 上实测。
- 2026-12-30（四）：**语音体验优化（B 先、A 后）**——B：NLU 同音/近音兜底（64 条真实模型基准两遍命中 53→62/64 = 96.9%）、`partial{sp}` / `partial{ep}` 先发反馈分层、SenseVoice 4 线程（重识别 P50 146→126 ms）、自适应提前端点、`lat.total`，协议与 B 文档同步，`server/BENCH.md` 记录，49 项测试全过；A：**v2.4**（`executeAsync` 后台执行 + 命中白闪 + >70 ms 补播 `heard` 轻点 + 完成 ok/err 与绿/红闪环、LISTEN 人声脉冲、超时失败音、tick 100 ms；KWS 喂帧 100→50 ms 并修复 JNI 按数组全长取样本的喂帧 bug，真机 `PERF avg=21.4 ms/frame util=43%` 无溢出），已装机 pid 10340，待用户实测反馈手感。
- 2026-12-30（五）：**B 方案通信加固 + L1 设备管理页（b0.3）**——响应及时性：会话结论拆两阶段，端点帧先 flush `partial{ep}` 再把 finish+第二遍+NLU 丢线程池（重识别期间事件循环照常回 pong/收帧/服务其他设备）；真实模型 ep→final 179–295 ms（改前 15 ms，ep 被重识别堵住）。稳定性：写后带超时 drain/背压（慢客户端踢除）、`SO_KEEPALIVE`、突发让出、cancel/顶替丢弃在途结论；`tests/net_stability.py` 6/6（进程内 mock + 真实模型服务端均过）。L1 管理：`data/devices.json` 注册表 + `:8767` 口令鉴权管理页（设备列表/在线/最近结果/活动、添加/重命名/禁用/启用/轮换 token 热生效并踢下线），2–3 台接入管理；不做自动发现。测试 56 项全过；`SERVER_VERSION=b0.3`；`config.json` 已启用 admin 并生成随机口令。
- 2026-12-30（六）：**原厂语音分析落地（A v2.5 + B b0.4）**——新增 `docs/original-voice-analysis.md`（TVS/思必驰前端只读分析）。A v2.5：KWS 通道独立 +3 dB 增益、oneshot 1 s 预缓存 + 唤醒后回溯 500 ms（每帧最多补喂 2 帧防录音缓冲溢出，重放里重复 wake 忽略）、LISTEN 4 s 沉默轻提示（`prompt` 音 + 琥珀环，`WAKE_GUARD_MS=450` 防唤醒音回响误判）、唤醒应答音 wake1/2/3 随机不重复、IDLE 态提示音播放期间屏蔽 KWS（`Beep.busy()`）、麦克风健康自检（`mic_silent`/`mic_clip` + 主界面状态行）；APK `龙猫语音助手-v2.5.apk` 19,779,966 B MD5 `71a7d6df944e9ded5f7622f50e433c07`，16:27 已装机（pid 10903），真机只读日志 `PERF 21.2 ms/frame util=42%`、`MIC diag=ok`，无溢出。B b0.4：`wake.ww{start,end}` oneshot 唤醒词段裁剪（真实模型「龙猫龙猫+回桌面」裁剪后 `exact 1.0`，不裁剪 `contains 0.429`）、`partial{wake:true}` 预反馈（33 ms 到端）、`wake.interrupt`/`src` 日志、`hello|ping diag` 白名单上报并显示在管理页；测试 60 项全过、`net_stability.py` 6/6。文档：`model_eval.md` §18、`server/BENCH.md` §6、协议 §3.2、各 README/说明书同步。
- 2026-12-30（七）：**A v2.6 词表修复「播放音乐」不打开 Dsub2000**——根因：`play_pause` 的「播放」「开始播放」在「播放音乐 / 开始播放音乐」开头先命中并 reset 流（18:44:44 日志 `HIT: play_pause__播放 → CMD play_pause ok`）。改动：`commands.json` 中 `open_music.say += 播放音乐`、`play_pause.say −= 播放/开始播放`（词表 53→52），`m1_gen_keywords.py` 改为直接调 `sherpa_onnx.text2token`（venv 的 `sherpa-onnx-cli.exe` 本机静默退出 1）。离线验证（`plan-a-ondevice/dev_test/plan_test_v26.md`）：手机 1902 整段「播放音乐」「现在开始播放音乐」→ `open_music(播放音乐)`、其余 63 命中不变、1857 不变；设备 12 段 `false_hits` 实录复验 4 dB 无收益且最静段出现「关机」底噪幻觉 → 增益保持 +3 dB。APK `龙猫语音助手-v2.6.apk` 19,779,998 B MD5 `2a66be478a6a4899364f8bc65b7444e2`，20:48 已装机（pid 12849），待用户真机实测「龙猫龙猫 播放音乐」。
- 2026-12-30（八）：**A v2.7 作者署名**——主界面标题下方新增「作者：略懂的大龙猫」（`MainActivity.AUTHOR`），版本号改为从 APK 清单读取（修掉 v2.6 界面仍显示 v2.5 的漂移）；语音逻辑同 v2.6。APK `龙猫语音助手-v2.7.apk` 19,779,997 B MD5 `d223e0635d770672fcae3b3c7f595f06`，20:51 已装机（pid 12971，`KWS gain=+3.0dB`，屏幕 OFF、音量未动）。
- 2026-12-30（九）：**A v2.8 失败音柔和化 + 主界面视觉改版**——失败/取消/超时音由 Kenney `error_007`（带噪、偏响）换成自合成柔和下行双音 B4(494)→G4(392)，360 ms、RMS 0.115、无噪缓起缓落（`gen_sfx.py:build_err_soft`，兜底合成音同步）；主界面重做：墨青渐变 Hero（图标/标题/版本/作者 + 状态胶囊 + 电平条）、4+4 指标磁贴 + 最近命中横幅、安装引导全部完成后自动收起、胶囊按钮/开关/命令标签、分类分组指令表、深色终端日志面板（逻辑与 v2.7 一致）。APK `龙猫语音助手-v2.8.apk` 19,808,672 B MD5 `cc84607dfb44264bb469082f2448edb6`，20:59 已装机（pid 13271，`err=360ms` 已加载，屏幕 OFF、音量未动）。
