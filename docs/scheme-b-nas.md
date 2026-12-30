# 方案 B 说明书：端侧门控 + NAS 识别 + 端侧执行（b0.4，服务端已实现 + 真实模型验证 + 优化 v1 + 通信加固与 L1 管理页 + 原厂借鉴协议扩展）

> 定位：与方案 A **并行、独立**的第二方案。叮当端只负责「唤醒门控、音频上行、执行、兜底」，局域网 x86 NAS 负责「流式语音识别（ASR）+ 指令理解（规则 NLU）」。独立包名、独立签名、独立服务端，**不与 A 共用同一个 APK**，两者可同时安装在同一台叮当上。
> 协议细节见 [`../plan-b-nas/protocol/protocol-v1.md`](../plan-b-nas/protocol/protocol-v1.md)；工程目录见 `plan-b-nas/`。

## 1. 已定边界（决策记录）

| 编号 | 决策 | 影响 |
|---|---|---|
| D1 | NAS 为 x86（x86_64，Docker） | 服务端用 Python + sherpa-onnx 官方 x86 wheel；无需交叉编译；CPU 单路流式识别足够 |
| D2 | 叮当走 Wi-Fi 2.4G | 上行 ≈ 32 KB/s（256 kbps），带宽不紧张；重点是抖动/重传的尾延迟治理（§6） |
| D3 | 不做知识问答 / LLM | 服务端只有 ASR + 规则 NLU；延迟与内存可控，不引入生成模型；NLU 未命中即 `nomatch` |
| D4 | 唤醒词放端侧 | 待机音频**不上传**；端侧 KWS 只认唤醒词作门控；默认候选「龙猫龙猫」，唤醒引擎与参数由 B 自行选型（§4.2） |
| D5 | B 为独立 App、独立包名、独立签名 | 包名 `com.local.dingvoice.nas`，显示名「龙猫语音助手 · NAS 版」；可与 A 并存，互不干扰 |
| D6 | 语音播报（TTS）暂不做，列为 P4 可选项 | 第一版全部用提示音（成功/失败/未命中）；TTS 是否做由你后续拍板 |
| D7 | **B 的模型选型、指令集、DSL、命令表全部独立设计**，不复制也不受限于 A | 两方案只共享设备与工程经验；B 按「整句 ASR + 规则 NLU」的特点自行设计参数化/整句指令集与自有 DSL；后续两方案可完全独立演进 |
| D8 | 唤醒词继续用「龙猫龙猫」 | 端侧 KWS 词表只含「龙猫龙猫」（P3 离线兜底时再加 6 词）；引擎与阈值仍由 B 自选/自标，词本身不变 |
| D9 | 指令集先沿用 §5.1 草案（21 条 / 225 说法 / 7 槽位模式） | 已落 `server/commands.json`；`reboot` 暂不加入（P2 再评估）；后续增删只改 NAS，端侧无需重装 |
| D10 | **采用两遍识别，且端侧先给反馈** | 第一遍流式出 `partial`；开口即发 `partial{sp:true}`（端侧轻量「在听」），端点时服务端**先于**重识别发 `partial{ep:true}`（端侧「说完、处理中」），第二遍离线重识别（P50 ≈126 ms，4 线程）出 `final`，执行后播结果音；`nomatch` 播未听懂/失败音。等待感被三段反馈吸收 |
| D11 | 不做语音回复（TTS） | 维持 D6：全部用提示音（唤醒 / 听到了 / 成功 / 失败 / 未命中）；`app/tts.py` 仅留占位 |

## 2. 架构与数据流

```
┌───────────────────────── 叮当（Android 8.1，Wi-Fi 2.4G）─────────────────────────┐
│  AudioSource ─► 唤醒门控（sherpa KWS「龙猫龙猫」，仅认唤醒词）                       │
│       │ 命中 → LISTEN 窗口（8 s，可延至 16 s）                                      │
│       ▼                                                                            │
│  NetClient ── TCP :8765 ──► hello / wake / 40 ms PCM 帧 / end      ◄── final/nomatch/ack │
│       │                                                                            │
│       └─► CommandExecutor（DSL 解释器；root / 设备管理器 / 写设置 降级）              │
│  兜底：NAS 不可达 > 1 s → KWS 临时启用 6 条本地兜底词（P3）；状态行显示 NAS 连接状态   │
└────────────────────────────────────────────────────────────────────────────────────┘
                                     │  ▲
                    上行：16 kHz/16-bit 单声道，仅说话时      下行：JSON 指令 / DSL
                                     ▼  │
┌──────────────────────────── NAS（x86_64，Docker）─────────────────────────────────┐
│  net.py（asyncio TCP，帧编解码，hello/token，心跳）                                   │
│    └► session.py（每连接一会话：IDLE → STREAMING → FINAL，20 s 上限）                 │
│         └► asr.py（sherpa-onnx 流式 zipformer int8 + 尾静音 300 ms 端点）             │
│              └► nlu.py（归一化 → 说法匹配 → cmd id + dsl；纯规则，< 10 ms）           │
│                   └► 回包 final / nomatch，写 logs/*.jsonl（文本/命令/各阶段耗时）     │
│  http :8766/health（模型名、会话数、版本）                                             │
└────────────────────────────────────────────────────────────────────────────────────┘
```

**一次交互的时序**

1. 端侧 KWS 命中「龙猫龙猫」→ 进入 LISTEN，同时确保 TCP 已连接（未连上则先握手，最多等 300 ms，否则提示音报错）。
2. 端 → NAS：`wake`；随后按 40 ms 一帧上行 PCM（边采边发，不等说完）。
3. NAS：流式 ASR 持续产出 `partial`；检测到尾静音 300 ms（端点）后先回 `partial{ep:true}`（**端侧据此立即给「听到了」反馈**，不必等结果），同时做第二遍离线重识别 + NLU，随后 `final`（含 `text / cmd / dsl / lat`）；未命中则 `nomatch`。
4. 端侧：`CommandExecutor.executeLine(dsl)` 执行，回 `ack {ok}`，播提示音（成功 / 失败 / 未命中），回 IDLE。
5. LISTEN 窗口到点（端侧 8 s / 16 s 上限）→ 端发 `end`，NAS 结束会话；待机期间**无任何上行**。
6. 若 `final.risk == "confirm"`（关机 / 重启）：端侧进入 8 s CONFIRM 窗口，期间只接受 `cmd=confirm_yes`（`dsl` 为空）的 `final` 才执行挂起命令，其余命中忽略并播提示音（规则在端侧强制，不依赖 NAS 状态）。

## 3. 端侧 App 设计（`plan-b-nas/client/`）

### 3.1 包与工程

| 项 | 取值 |
|---|---|
| 包名 / 显示名 | `com.local.dingvoice.nas` / 「龙猫语音助手 · NAS 版」 |
| 版本 | b0.1 起（versionName `b0.1`，versionCode 从 1 起） |
| 签名 | 独立 keystore `dv-nas.jks`（storepass/keypass 自定，不与 A 共用 `dv.jks`） |
| 构建 | 与 A 同款无 Gradle 方式（`build.sh` 复制自 A 改造：aapt/javac/dx/zipalign/apksigner）；仅 `armeabi-v7a` |
| 服务 | 前台服务 + `WifiLock` + 电池白名单；开机自启（`BootReceiver`） |

### 3.2 复用与改动

直接复制自 A 的模块仅作**起步代码**（在 B 目录内独立维护，不要求与 A 保持一致，可自由改写、替换或弃用）：`AudioSource`、`CommandExecutor`、`Root`、`LockAdmin`、`Caps`、`Prefs`、`Logs`、`Beep`、`FloatingMic`、`KwsEngine`。B 的模型、KWS 参数、DSL 动词集、命令表与执行逻辑均为 B 自有（§4.2、§5）。

B 新增 / 替换：

| 模块 | 说明 |
|---|---|
| `NetClient` | TCP 长连接：帧编解码（协议 v1）、`hello/wake/end/ack`、2 s 心跳（6 s 无 pong 判死）、指数退避重连（1→2→4→8 s）、`TCP_NODELAY`、上行 1.5 s 环形缓冲（断线重连后仅补发本会话未确认的尾段，不跨会话补发） |
| `MainActivity`（B 版） | 状态行：NAS 连接状态、最近识别文本、最近命令与结果；配置区：NAS 地址/端口、token；引导卡精简为「录音权限 / 悬浮窗 / 电池白名单 / Root（可选）」+ NAS 连接测试按钮；指令表由本地 `commands.json` 只读展示 |
| 唤醒与窗口 | 端侧唤醒（D4、D8）：命中唤醒词「龙猫龙猫」（+ P3 兜底词）进入 LISTEN；8 s / 说话延长至 16 s 作为起步窗口，B 可独立调整；KWS 引擎、词表与阈值由 B 自行选型与标定（§4.2，不继承 A 的权重 4.0 / 阈值 0.03）。收到 `partial{ep:true}` 时端侧立即播「听到了」反馈音（端侧先反馈，D10） |
| 兜底（P3） | 心跳断开 > 1 s 时启用 KWS 兜底词表：`screen_off / vol_up / vol_down / mute / home / play_pause`；NAS 恢复后自动关闭兜底词表、只留唤醒词。NAS 完全离线且未到 P3 时，唤醒只播「NAS 未连接」提示音 |

### 3.3 配置项（`Prefs`）

| 键 | 默认 | 说明 |
|---|---|---|
| `nas_host` / `nas_port` | 无 / `8765` | 在引导卡/设置里填；不做 mDNS 自动发现（可选后续） |
| `nas_token` | 无 | 服务端 `config.json` 里为设备配的 token（16 位 hex） |
| `nas_auto_fallback` | `true` | NAS 离线是否启用本地兜底词表（P3） |

## 4. NAS 服务端设计（`plan-b-nas/server/`）

### 4.1 技术栈与部署

- Python 3.11+（asyncio），`sherpa-onnx`（PyPI x86_64 wheel），无数据库；**Docker Compose 一键起**。
- 容器：`python:3.11-slim` + `requirements.txt`（`sherpa-onnx`、`numpy`、`pyyaml`）；模型不进镜像，挂载 `./models`。
- 端口：`8765/tcp`（设备协议，`EXPOSE` + compose 映射）；`8766/tcp`（仅 LAN 的 HTTP `GET /health`）；`8767/tcp`（仅 LAN 的 L1 管理页，`admin.password` 非空时监听）。
- 资源预估：流式 zipformer int8 模型约 100–200 MB；进程常驻内存约 300–600 MB；x86 4 核（J4125 / N100 级）单路 RTF ≈ 0.1–0.3（以 P0 实测为准，目标 < 0.5）；无需 GPU。

### 4.2 模型选型（B 独立选型，P0 现场评测定稿）

> 原则：只看 B 自己的指标（命令整句准确率、RTF、尾块延迟、内存、误唤醒），**不要求与 A 同模型、同参数**。A 的 `assets/model`、`keywords.txt` 仅作对照参考；B 的模型放 `plan-b-nas/server/models/` 与 `plan-b-nas/client/assets/` 各自管理。

| 用途 | 候选（P0 对比评测） | 备注 / 取舍 |
|---|---|---|
| 端侧唤醒 KWS | ① sherpa-onnx KWS（中文关键词，B 自定词表与阈值）② openWakeWord ③ Porcupine（需 AccessKey） | 看唤醒召回、误唤醒、内存/CPU（1 GB 设备）、首响；词表与阈值在 B 内重新标定，不沿用 A 的 4.0 / 0.03 |
| 流式 ASR（基线） | ① sherpa-onnx streaming zipformer（中文 / 中英双语，int8）② sherpa-onnx streaming paraformer（中文，非自回归） | 流式出 partial、尾块快；目标单路 RTF < 0.5、命令整句字准 ≥ 95%、尾块 < 150 ms |
| 两遍识别（**D10 采用**） | 流式 ASR 出 partial；尾静音后先回 `partial{ep:true}`（端侧即时反馈），再对整段（≤16 s）用 SenseVoice-small 或 FunASR / Paraformer 离线模型重打分出 final | CPU 上 SenseVoice-small 很快、中文短句准；提高准确率上限，代价 final 多 100–300 ms；P1 做 A/B 定是否默认开 |
| whisper.cpp（对照候选） | small / medium int8 | 中文短命令准确率与 CPU 延迟通常不占优，不优先 |
| 端点 VAD | 能量门限 + 尾静音 300 ms（可配 250–450 ms）；可换 Silero / TEN-VAD 提升噪声下端点准确率 | 不足一帧补零对齐；端侧 `end` 早于端点时以 `end` 冲刷 |
| TTS（P4，可选） | sherpa-onnx VITS 中文、Piper 中文（16 kHz 输出） | 仅当 D6 改为「做」时启用 |

- 配置示例里的 `model_dir` 随选型结果改（上例先按 streaming zipformer 写）；若启用两遍识别，`asr` 下增加 `rescore_model_dir`。

### 4.3 组件

| 文件 | 职责 |
|---|---|
| `app/main.py` | 入口：加载配置与模型，启动 TCP 接入层与 HTTP health |
| `app/net.py` | 帧编解码（4 B 长度 + 1 B 类型 + payload）、`hello` 鉴权、心跳、会话分发 |
| `app/session.py` | 会话状态机与超时（hello 后 5 s 无 wake 视为空闲；会话最长 20 s；到点强制 final 或清理） |
| `app/asr.py` | sherpa-onnx 流式识别器封装：feed(PCM) → partial；静音检测 → final；句柄复用/预热 |
| `app/nlu.py` | 文本归一化（全半角、去标点空白）→ 匹配命令（见 §5）→ `cmd / dsl / risk / score` |
| `app/tts.py` | P4 可选：文本 → 16 kHz PCM 下行 |
| `app/config.py` | 读取 `config.json` 与 `commands.json`，校验命令 id 集合（**实现为 JSON 而非 YAML**：核心只用标准库，NAS 容器少一个依赖） |
| `app/protocol.py` | 帧编解码与常量（**实现新增**：把编解码从 `net.py` 拆出，便于单测与脚本复用） |
| `app/vad.py` | 能量端点（**实现新增**：dBFS RMS + `min_speech_ms` / `silence_ms`，独立于会话便于替换 Silero/TEN-VAD） |
| `logs/*.jsonl` | 每次会话一行或多行：时间、设备、文本、cmd、命中方式、各阶段耗时 `ep/asr/nlu`、RTT；可选保存原始上行音频（排查用，默认关） |

### 4.4 配置示例（`config.example.json`）

```json
{
  "server": {"host": "0.0.0.0", "port": 8765, "health_port": 8766,
             "hb_s": 2, "rx_timeout_s": 6, "hello_timeout_s": 5, "max_session_s": 20},
  "devices": [{"sn": "SN-DEMO-0001", "token": "0123456789abcdef"}],
  "asr": {
    "kind": "mock",
    "mock_text": "息屏", "mock_char_ms": 200,
    "model_dir": "./models/streaming-zipformer",
    "num_threads": 2, "decoding_method": "greedy_search", "provider": "cpu",
    "rescore": {"enabled": false, "kind": "sense_voice", "model_dir": "./models/sense-voice",
                "num_threads": 2, "use_itn": true, "language": "zh"}
  },
  "vad": {"speech_db": -40.0, "min_speech_ms": 120.0, "silence_ms": 300.0},
  "nlu": {"commands": "./commands.json", "contains_min_len": 3, "fuzzy_min_len": 4, "fuzzy_max_dist": 1},
  "log": {"dir": "./data/logs", "save_audio": false, "audio_dir": "./data/audio"}
}
```

- `asr.kind`：`mock`（无模型，逐字吐 `mock_text`，用于 P0 链路与全部测试）/ `sherpa`（流式 zipformer，模型在 `asr.model_dir`）。
- `asr.rescore.enabled=true` 开启两遍识别（D10）；`mock_rescore_text` 可在 mock 下模拟第二遍结果。
- 相对路径按配置文件所在目录解析；`--port / --asr / --mock-text / --speech-db / --silence-ms` 等可用命令行覆盖。

## 5. B 指令集、DSL 与 NLU（独立于 A，草案）

> 原则：**不复制、不受限**于 A 的 16 条命令 / 53 词条与 A 的 DSL 动词集。B 按「整句 ASR + 规则 NLU」的特点重新设计——支持参数化命令（槽位）、通用确认、自然句式；A 的字段结构与 v1.6 短词误伤教训仅作参考。以下为 v0.1 草案，P1 前定稿。

### 5.1 指令集草案（约 20 条；权威文件 `plan-b-nas/server/commands.json`）

| 类别 | 命令 id | 示例说法（自然句式） | DSL 动作 | 能力 | 风险 |
|---|---|---|---|---|---|
| 系统 | `home` | 回桌面 / 回到主界面 / 退出应用 | `home` | base | safe |
| 系统 | `back` | 返回 / 返回上一层 | `back` | base | safe |
| 系统 | `screen_off` | 息屏 / 把屏幕关掉 / 熄灭屏幕 | `screen.off` | root \| admin | safe |
| 系统 | `shutdown` | 关机 / 把设备关掉 | `power.shutdown` | root | confirm |
| 系统 | `confirm_yes` | 确认 / 确定 / 是的 | （空，确认动作） | — | safe |
| 媒体 | `play_pause` | 播放 / 暂停 / 继续播放 | `media.key play_pause` | base | safe |
| 媒体 | `next_track` | 下一首 / 换一首 | `media.key next` | base | safe |
| 媒体 | `prev_track` | 上一首 / 上一曲 | `media.key prev` | base | safe |
| 媒体 | `vol_up` | 大声一点 / 音量加一点 / 声音大很多 | `volume.delta music {n}`（默认 1；「很多」=3） | base | safe |
| 媒体 | `vol_down` | 小声一点 / 音量减 | `volume.delta music -{n}` | base | safe |
| 媒体 | `volume_set` | 音量调到 30 / 把音量设为百分之五十 | `volume.set music {n}`（0–100） | base | safe |
| 媒体 | `mute` | 静音 / 关闭声音 | `volume.mute music` | base | safe |
| 显示 | `bright_up` | 亮一点 / 调亮一些 | `brightness.delta {n}`（默认 25） | perm:WRITE_SETTINGS | safe |
| 显示 | `bright_down` | 暗一点 / 调暗 | `brightness.delta -{n}` | perm:WRITE_SETTINGS | safe |
| 显示 | `brightness_set` | 亮度调到 60 / 亮度设为一半 | `brightness.set {n}`（0–100） | perm:WRITE_SETTINGS | safe |
| 应用 | `open_settings` | 打开设置 / 进设置 | `app.launch settings` | base | safe |
| 应用 | `open_music` | 打开音乐 | `app.launch music` | base | safe |
| 应用 | `open_cast` | 打开投屏 / 开始投屏 | `app.launch cast` | base | safe |
| 应用 | `open_tomato` | 打开番茄时钟 | `app.launch tomato` | base | safe |
| 控制 | `listen_again` | 继续听 / 再听一次 / 还有 | `listen`（端侧重开 LISTEN） | base | safe |
| 控制 | `cancel` | 取消 / 算了 / 不用了 | `cancel`（端侧清空窗口与挂起命令） | base | safe |

- 与 A 的差异（有意为之）：新增 `back`、通用 `confirm_yes`、`cancel`、`listen_again`、`reboot`（P2 评估）；`volume_set` / `brightness_set` 为**参数化命令**；`mute` 用 `volume.mute` 动词；增减音量/亮度支持「一点 / 很多」档位；应用映射（`apps`）B 自行维护。
- 端侧 B 执行器不依赖命令 id 表：只解释 NAS 下发的 `dsl`（未知动词或参数 → `ack ok=false, err=unknown_verb`），因此**新增说法、槽位甚至新动作组合只改 NAS**，只要动词在 B 的 DSL 集合内。
- **落地（D9）**：`server/commands.json` 已按本表 + 自然说法扩充为 **21 条命令 / 225 条说法 / 7 条槽位正则**；`confirm_yes` 含「确认关机 / 确定关机」等确认语；`reboot` 暂不加入。

### 5.2 B 自有 DSL 动词集

| 动词 | 说明 | 相对 A |
|---|---|---|
| `media.key <play_pause\|next\|prev\|stop>` | 媒体键 | 扩展 `stop` |
| `volume.delta <stream> <±n>` / `volume.set <stream> <0-100>` / `volume.mute <stream>` | 音量 | **新增参数化 `set` 与 `mute`** |
| `brightness.delta <±n>` / `brightness.set <0-100>` | 亮度（0–100 由执行器映射到系统 0–255） | **新增参数化 `set`** |
| `app.launch <key\|pkg>` / `app.launchName <label>` | 启动应用 | 同思路，B 自带 `apps` 表 |
| `home` / `back` | 桌面 / 返回 | **`back` 为 B 新增** |
| `screen.off` / `screen.wake` | 息屏（root → lockNow 降级）/ 点亮 | 同思路 |
| `power.shutdown` / `power.reboot` | 关机 / 重启（仅 root；risk=confirm） | **`reboot` 为 B 新增，P2 评估启用** |
| `beep <ok\|err\|wake\|arm\|nomatch>` | 提示音 | 扩展 `nomatch` |
| `listen` / `cancel` | 重开聆听 / 取消当前会话 | **`cancel` 为 B 新增** |
| `wait <ms>` / `keyevent <code>` | 延迟 / 注入按键 | **B 新增（组合动作用）** |
| `shell <cmd>` | 仅 root | 同思路，B 可收紧 |
| `tts.say <text>` | P4 预留 | 仅 D6 改为「做」时启用 |

### 5.3 `commands.json`（B 版 schema 草案）

```json
{
  "version": 1,
  "commands": [
    {
      "id": "volume_set", "label": "设置音量", "cat": "媒体",
      "patterns": ["音量(?:调到|设为|设置为)?(?P<n>\\d{1,3})", "(?:把)?声音(?:调到|设为)(?P<n>\\d{1,3})"],
      "say": ["音量调到三十", "把音量设为五十", "声音大一点", "音量加"],
      "actions": ["volume.set music {n}"],
      "params": {"n": {"min": 0, "max": 100, "clamp": true}},
      "cap": "base", "risk": "safe"
    }
  ],
  "apps": {"settings": {"pkg": "com.android.settings", "name": "设置"}}
}
```

- `patterns`：正则槽位（命名组 `{n}` 填入 `actions`），优先于 `say`；按**整句**匹配，自动允许礼貌前缀（请 / 帮我 / 帮忙 / 麻烦 / 给我 / 那就）与语气后缀（吧 / 啊 / 呀 / 呢 / 哦 / 嘛 / 哈）。
- `say`：无槽位说法；条目可写成 `{"text": "...", "actions": [...]}` 覆盖该说法的动作（档位词用，如「声音大很多」→ `volume.delta music 3`）。
- `params`：数值参数写 `{"min", "max", "clamp"}`（`clamp: true` 越界钳制并记录；`false` 则继续尝试其他规则）；档位参数写枚举映射 `{"map": {"一点": 1, "很多": 3}, "default": 1}`。
- 端侧 B 只读展示用副本（`client/assets/commands.json`），执行以 NAS 下发的 `dsl` 为准；两侧无需逐字一致。

### 5.4 NLU 匹配顺序（归一化后）

1. **归一化**：NFKC 全半角统一、转小写、去标点空白（只保留 ASCII 字母数字、`%` 与汉字）；中文数字（含「一半」→ 50）在槽位解析时转成数值（「三十」→ 30，「百分之五十」→ `百分之` 前缀 + 50）。
2. **槽位模式**：按命令表顺序整句匹配 `patterns`，命中后校验 `params`（越界按策略钳制或拒绝，枚举按 `map` 取值）→ 命中即返回，`match="pattern"`，`score=1.0`。
3. **精确说法**：`say` 归一化后完全相等 → `match="exact"`。
4. **包含匹配**：整句包含某说法、最长优先且唯一；**长度 ≤ 2 字的短说法只允许精确匹配**（吸取 A v1.6 短词误伤教训）→ `match="contains"`。
5. **模糊匹配**：与某说法（长度 ≥ 4）编辑距离 ≤ 1 且长度差 ≤ 1 → `match="fuzzy"`，`score` 递减。
6. 都不中 → `nomatch {reason:"no_rule"}`。

- 消歧：`pattern > exact > contains（更长优先）> fuzzy`；同优先级并列且无法用更长说法区分 → `nomatch`（宁可不做，不可做错）。同一命令、同一动作的多条近似说法并列不算歧义（如「把屏幕关掉 / 把屏幕关了」）。
- 二次确认：`shutdown` / `reboot` 的 `risk="confirm"`；端侧进入 8 s CONFIRM 窗口，只接受 `cmd="confirm_yes"`（`dsl` 为空）才执行挂起命令，其余命中忽略并播提示音。

## 6. 2.4G Wi-Fi 专项

| 项 | 数值 / 对策 |
|---|---|
| 上行带宽 | 16 kHz × 16 bit × 1 ch = 32 KB/s ≈ 256 kbps；40 ms 帧 = 1280 B。占 2.4G 802.11n 实传（3–6 MB/s）的 5% 量级，带宽不是问题 |
| 重点风险 | 2.4G 信道拥挤 / 蓝牙共存 / 邻居 AP 干扰 → 重传造成尾延迟尖峰；端侧 `TCP_NODELAY` 关闭 Nagle，每帧立即发送；服务端不回包也能靠 ASR 端点推进 |
| 断流兜底 | 2 s 心跳、6 s 无 pong 判死；重连 1→2→4→8 s 退避；会话内环形缓冲 1.5 s，重连成功且仍在 LISTEN 窗口内补发尾段；否则放弃本句播「网络异常」提示音 |
| 保活 | 前台服务 + `WifiLock(WIFI_MODE_FULL_HIGH_PERF)` + 电池白名单（已 root 时自动加白）；`onCreate/onResume` 时探测并显示 NAS 连通性 |
| 验收要求（P0 实测） | 正常负载下 30 min 连续心跳 0 断流；RTT P50 ≤ 30 ms、P95 ≤ 100 ms；人为干扰（同信道大流量下载）下 P95 ≤ 250 ms 且会话可恢复 |

## 7. 时延预算（尾音结束 → 动作开始）

| 环节 | 典型 | 说明 |
|---|---|---|
| 端侧尾静音判定 / 窗口收尾 | 150–300 ms | 与 NAS 端点取先到者；LISTEN 到点强制 `end` |
| 上行尾包（2.4G） | 20–60 ms | 拥塞时可到 100–200 ms |
| NAS 流式 ASR 尾块 | 50–150 ms | RTF 0.1–0.3，尾块含重打分 |
| NLU | < 10 ms | 纯规则字符串匹配 |
| 下行 `final`（2.4G） | 10–40 ms | |
| 端侧执行 | 30–500 ms | 屏幕/音量/媒体键毫秒级；启动 App 约 0.3–0.8 s |
| **合计（规则型）** | **0.4–1.0 s** | 验收目标：P50 ≤ 0.8 s、P95 ≤ 1.5 s（Wi-Fi 正常负载、近场） |

对比：方案 A 的唤醒+命令约 0.2–0.5 s；B 多出约 0.2–0.5 s，换来整句识别、开放说法与集中调参。

## 8. 协议摘要（详见 `protocol-v1.md`）

- 传输：TCP `8765`，明文（仅 LAN）；帧 = `uint32 len (BE) | uint8 type | payload`，`type 0x01` JSON 控制帧（UTF-8），`type 0x02` PCM 音频帧（s16le / 16 kHz / mono，建议 40 ms = 1280 B）。
- 控制消息：`hello / hello_ok / err / wake / end / partial / final / nomatch / ack / ping / pong`；`speak / speak_end` 为 P4 TTS 预留。
- 鉴权：`hello.token` 必须匹配 `config.json` 中该设备 SN 的 token，否则 `err bad_token` 并断开。
- 语义：`final.cmd` 为 B 自有命令 id、`final.dsl` 为 B 自有 DSL（§5）与 `final.match`（`pattern/exact/contains/fuzzy`）；本协议只用于方案 B，与方案 A 的广播接口无关。

## 9. 工程目录规划

```
plan-b-nas/
├── README.md                     ← 目录说明与状态
├── protocol/protocol-v1.md       ← 协议规范 v1
├── server/                       ← NAS 服务端（P0 链路 + P1/P2 服务端核心已实现）
│   ├── Dockerfile / docker-compose.yml / requirements.txt / .dockerignore
│   ├── config.example.json       ← 复制为 config.json 并填 SN / token
│   ├── commands.json             ← B 权威命令表（21 条 / 225 说法 / 7 槽位模式）
│   ├── app/{main,config,protocol,net,session,vad,asr,nlu,tts}.py
│   ├── models/                   ← 挂载模型（不进镜像）；README 说明放哪些文件
│   ├── data/                     ← 运行时 logs/ 与 audio/
│   └── tests/{test_nlu,test_protocol,sim_client,soak_heartbeat}.py
└── client/                       ← 叮当 B App（未开始，下一步）
    ├── AndroidManifest.xml / res/ / assets/（KWS 模型与词表）
    ├── src/com/local/dingvoice/nas/
    │   └── MainActivity / VoiceService / KwsEngine / AudioSource / NetClient /
    │       CommandExecutor / Root / LockAdmin / Caps / Prefs / Logs / Beep / FloatingMic
    └── build.sh
```

## 10. 实施阶段与验收

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| **P0 链路打通** | 服务端最小实现（只回显 `final{text:"echo",cmd:"",dsl:[]}`）+ 端侧 `NetClient`/`VoiceService` 采集上行；先跑通「唤醒 → 音频上行 → 回包」 | 30 min 心跳 0 断流；RTT P50 ≤ 30 ms / P95 ≤ 100 ms；回显首包尾延迟 ≤ 150 ms；真机日志可对照 `dev_test/live_v19.log` 格式 |
| **P1 识别** | 接入流式 ASR + 端点（可做两遍识别 A/B）；**自建 B 整句命令语料**（自然句式 / 参数化说法 / 负样本，约 200–300 条，TTS 合成 + 真人补录；A 的旧录音仅作冷启动对照）；`partial/final` 上屏 | 近场整句命令命中 ≥ 95%；远场弱声（-45 dBFS / 5 dB SNR）≥ 85%；参数化命令（音量/亮度设值）数值正确率 ≥ 95%；RTF < 0.5；产出模型选型结论（流式 / 两遍 / 端点 / KWS） |
| **P2 理解与执行** | B 指令集草案（§5.1，约 20 条）落地 `commands.json` + NLU（槽位/精确/包含/模糊）+ 下发 B DSL + `ack` + 关机二次确认；端侧 B 的 DSL 执行器实现（可参考 A 起步、按 §5.2 扩展动词） | §5.1 全部命令真机全通（root 可用）；断网 / 重连 / 超时 / 未知动词 / 参数越界 5 类异常有明确提示音且不误执行 |
| **P3 兜底与配置** | 端侧引导卡（NAS 地址/端口/token、连接测试）、状态行识别文本、NAS 离线本地兜底 6 条 | 拔掉 NAS 网线 1 s 内进入兜底；6 条兜底词全部可用；恢复后 3 s 内回到在线识别 |
| **P4 可选** | TTS 语音播报（VITS，半双工）、多设备并发、原始音频留档开关 | TTS 首字节 ≤ 800 ms、播报期间不误唤醒；多设备并发时单路 RTF 仍 < 0.5 |

**进度（b0.4，2026-12-30）**

| 项 | 状态 |
|---|---|
| P0 链路（服务端侧） | ✅ mock 识别下端到端跑通：`sim_client` 命中（`final screen_off`，`lat.ep=320`）、纯静音 `nomatch no_speech`、错 token `err bad_token`、`no_rule`；60 项测试全过；`net_stability.py` 6/6（半开 6 s 判死、RST、重连风暴、错误隔离、并发会话下 ping）；回环 soak 12 s / 24 次 ping：P50 0.58 ms、P95 1.11 ms、0 丢包 0 断流；Docker 文件已写、待 NAS 实测 |
| P1 识别（服务端侧） | ✅ 真实模型本机端到端验证：`SherpaStreamingRecognizer`（流式 zipformer int8）+ `SherpaOfflineRescorer`（SenseVoice int8，4 线程）+ 能量端点 + `partial{sp}` / `partial{ep:true}` 先反馈后 final；64 条 TTS 噪声语料两遍 NLU 命中 **53/64 → 62/64（96.9%）**（NLU 同音/近音兜底贡献 12 条），端到端 `lat.total ≈ 450–510 ms`；b0.3 通信加固：`partial{ep}` 先 flush 再进线程池重识别（ep→final 179–295 ms，改前 15 ms）、带超时 drain/背压、重识别期间 ping P50 1 ms / max 67 ms（`server/BENCH.md` §5）；⏳ NAS Docker 内实测；⏳ B 自建整句语料与多声学条件未做 |
| P2 理解与执行（服务端侧） | ✅ `commands.json`（21 条 / 225 说法 / 7 槽位）+ NLU（槽位/精确/包含/同音近音兜底/模糊/参数钳制/歧义拒识）+ `final{cmd,dsl,risk,score,match,lat}` + `ack` 记录 + `confirm_yes` 语义（确认由端侧强制）；⏳ 端侧执行器与真机全通待做 |
| L1 设备管理（b0.3） | ✅ `data/devices.json` 注册表 + 管理页 `http://<nas-ip>:8767/`（口令鉴权）：设备列表/在线/最近结果/活动日志、添加/重命名/禁用/启用/轮换 token/删除，热生效并踢下线；2–3 台接入管理；不做自动发现（端侧手填 NAS IP） |
| 原厂借鉴协议扩展（b0.4） | ✅ `wake.ww{start,end}` oneshot 唤醒词段裁剪（上限 10 s；真实模型「龙猫龙猫+回桌面」裁剪后 `exact 1.0`，不裁剪 `contains 0.429`）、`partial{wake:true}` 唤醒预反馈（33 ms 到端）、`wake.interrupt`/`src=tap/key` 日志、`hello`/`ping` 的 `diag` 6 字段白名单上报并在管理页设备行展示；60 项测试全过、`net_stability.py` 6/6（`server/BENCH.md` §6、`docs/original-voice-analysis.md` §6） |
| 端侧 B App | ⏳ **未开始**（下一步：工程骨架 → 复制并改写 A 的起步模块 → `NetClient` → LISTEN 上行 → 执行 NAS 下发的 DSL → 端点反馈音 → 引导卡/状态行；传输层稳定性规则见协议 §3.1） |
| P3 兜底与配置 | ⏳ 未开始（服务端已支持 `config.json` 配 SN/token） |

## 11. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| NAS 成为单点 | 断网后 B 只能兜底 | 端侧本地兜底 6 条（P3）；NAS 失联提示音；A 方案原样保留可随时切回 |
| 2.4G 抖动 / 重传 | 尾延迟尖峰、断线 | `TCP_NODELAY`、40 ms 小帧、心跳与退避重连、环形缓冲补发、P0 专项压测 |
| ASR 端点截断短命令 | 「息屏」被截成半句 | 尾静音 250–400 ms 可调；P1 可选「会话最后 1.5 s 整句重识别」兜底 |
| 短说法被整句误命中 | 闲聊误执行 | 长度 ≤ 2 字仅精确匹配；模糊仅对 ≥ 4 字说法；并列即 `nomatch` |
| 兜底词表与救援冲突 | 在线时 KWS 误认命令词 | 兜底词表仅在心跳断开 > 1 s 后启用；在线时只认唤醒词 |
| NAS 常驻内存占用 | x86 NAS 一般充裕（0.3–0.6 GB） | 模型 int8；整理/compose 可设 `restart: unless-stopped`；不需要 GPU |
| 隐私 | 音频离开设备 | 只在 LISTEN 窗口内上行，待机零上行；仅 LAN 监听、token 白名单；默认不存原始音频，留存开关默认关 |
| 版本漂移 | 端/服务端协议不一致 | `hello` 携带 `proto:1`；不匹配 `err bad_proto`；新增字段只增不改、忽略未知字段 |

## 12. 与方案 A 的关系

- **共用（仅物理与流程）**：同一台叮当设备与麦克风；设备红线（未经同意不主动升音量 / 放音 / 改可感知状态）；装机与只读日志采集流程；能力分级的**思路**（root / 设备管理器 / 写设置）与提示音风格可参考。
- **不共用（B 全部独立）**：APK、包名、签名、进程、数据目录；**模型与参数**（唤醒 KWS、ASR、端点、阈值、束宽）；**指令集与命令表**（B 自建，不复制 A 的 16 条 / 53 词条）；**DSL 动词集**（B 可扩展参数化动词）；协议；服务端（仅 B 有）。
- **设计参考而非继承**：A 的 `commands.json` 字段结构、DSL 解释器思路、v1.6 短词误伤教训、v2.3 引导卡可作参考，B 按 ASR 特性重新设计；两套方案后续可各自独立演进，互不要求同步升级。
- **同机并存**：两包名不同、签名不同；同一时刻只有一个 App 占用麦克风（前台服务），测试时切换使用即可。

## 13. 决策与待定项

**已定（2026-12-30，详见 §1 D8–D11）**

- 唤醒词：继续用「龙猫龙猫」。
- 指令集：先沿用 §5.1 草案（21 条，`reboot` 暂不启用）。
- 两遍识别：采用；端侧在收到端点信号 `partial{ep:true}` 时先给反馈（「听到了」提示音），再等第二遍的 `final`。
- 语音回复（TTS）：不做（仍列 P4 可选方向，不在当前范围）。
- 管理面（2026-12-30）：做 L1 管理页（`data/devices.json` 注册表 + `:8767` 口令鉴权），不做自动发现（端侧手动填 NAS IP）；多设备按 2–3 台接入管理（不同时唤醒）设计。

**仍待定**

1. 端侧兜底 6 条词是否按 §3.2 组合（息屏 / 音量± / 静音 / Home / 播放暂停），或增删（P3）。
2. NAS 是否需要保存识别音频用于调参（默认关，仅日志；`log.save_audio` 已预留）。
3. ~~是否需要多设备同时接入~~ → 已定 2–3 台接入管理（不同时唤醒，已由 b0.3 支持）；更多并发与同时说话留 P4。
4. `reboot` 是否在 P2 之后启用。
5. 两遍识别用 SenseVoice-small 还是 Paraformer 作第二遍（P1 在 NAS 上用 B 自建语料 A/B 定）。
