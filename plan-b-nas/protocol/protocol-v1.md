# 方案 B 协议规范 v1（叮当端 ↔ NAS 服务端）

- 状态：v1（b0.1 服务端已按本文件实现；`partial.sp`、`partial.ep`、`match=homophone`、`lat.total`、`nomatch.lat`、`hello_ok.two_pass` 为向后兼容的追加字段/取值，旧端忽略即可；**b0.4 追加**：`wake.ww` / `wake.interrupt` / `wake.src` 取值 `key`、服务端 `partial{wake:true}` 预反馈、`hello`/`ping` 可选 `diag` 诊断上报——全部为可选字段/新增字段，旧端忽略即可）
- 适用范围：**仅方案 B**（叮当 B App ↔ NAS 服务端）；与方案 A 的 adb 广播接口、`commands.json`、DSL 均无关，A 的消息格式不约束本协议
- 传输：TCP，默认端口 **8765**（`8766/tcp` 为 HTTP `GET /health`，不承载本协议）
- 编码：控制帧 JSON（UTF-8，紧凑无换行）；音频帧二进制
- 设计取向：极简、可手工构造（便于用 `nc`/Python 脚本自测）、对未知字段宽容、对错误状态显式回报

## 1. 帧格式

```
+----------------+------------+---------------------------+
| length (u32 BE)| type (u8)  | payload (length - 1 bytes)|
+----------------+------------+---------------------------+
```

| 字段 | 说明 |
|---|---|
| `length` | 紧随其后的字节数（= 1 + len(payload)）；大端无符号 32 位；合法范围 2 … 65535，超出 → `err bad_frame` 并断开 |
| `type` | `0x01`：JSON 控制帧（payload 为 UTF-8 JSON 对象）；`0x02`：PCM 音频帧；其余保留，接收方忽略并记日志 |
| `payload` | 见上；类型未知的 JSON 字段一律忽略（向前兼容） |

## 2. 音频格式

| 项 | 规定 |
|---|---|
| 采样 | 16000 Hz，16-bit signed little-endian，单声道，无头部裸 PCM |
| 帧长 | 建议 40 ms = **1280 B**；允许 20–100 ms（640–3200 B）；首尾帧可更短；单帧须为偶数字节（否则丢弃该帧） |
| 方向 | v1 只有上行（端 → NAS）；下行音频仅 P4 TTS 的 `speak` 预留 |
| 发送时机 | 仅在一个会话内（`wake` 之后、`final`/`nomatch`/`end` 之前）；音频帧不带 `sid`，属于当前唯一活动会话 |

## 3. 连接、心跳与会话

- 每个设备保持**一条**长连接；断线后由端侧重连（退避 1→2→4→8 s，建议 ±20% 抖动）；服务端支持 2–3 台设备各自独立连接与会话。
- 连接建立后 **5 s 内**必须完成 `hello`，否则服务端主动断开。
- 心跳：任一方每 **2 s** 发一次 `ping`（带 `ts`），对方立即回 `pong`（原样带回 `ts`）；**6 s** 未收到任何帧判定对端死亡并断开。
- 会话：端侧为每次唤醒生成一个自增/随机的 `sid`（u32）；`wake` 开启新会话（若上一会话未结束，服务端丢弃旧会话上下文并以新 `sid` 为准，仅允许一个活动会话）。`sid` 出现在该会话所有下行消息与端侧 `end`/`ack` 中。
- 会话上限 **20 s**（端侧 LISTEN 最长 16 s + 余量）：到点服务端若已有识别文本则下发 `final`，否则 `nomatch {reason:"no_speech"}`，之后忽略该会话的音频帧，直到下一个 `wake`。

### 3.1 传输层稳定性规则（b0.3 起）

服务端（已实现，`server/app/net.py`）：

- 写后带超时 `drain`（`server.drain_timeout_s` 默认 5 s）：客户端长时间不读（半开 / 卡死）→ 记 `slow_client` 并断开，写缓冲不无限增长。
- `TCP_NODELAY` + `SO_KEEPALIVE`；每处理一帧让出事件循环，突发多帧不饿死心跳。
- **结论两阶段**：端点帧先把 `partial{ep:true}` 写入并 flush，再把流式收尾 + 第二遍重识别 + NLU 放到工作线程（`asyncio.to_thread`）；期间事件循环照常回 `pong`、收新帧、服务其他设备。重识别结束前收到 `end{cancel}` 或新 `wake` → 在途结论作废、不下发。
- 单连接单会话；端点后的音频帧直接丢弃（容忍尾帧）；重复 `end`/`ack` 幂等容错。

端侧（B App 必须实现，参考 `server/tests/net_stability.py` 的 `Client`）：

- `TCP_NODELAY`；连接超时 3 s；`hello` 后 3 s 未收到 `hello_ok` 视为失败。
- 独立读循环持续读，不因 UI / 命令执行阻塞；收到服务端 `ping` 立即回 `pong`；同时自己每 2 s 发 `ping`，**6 s 无任何入帧判死**并断开重连。
- 重连退避 1→2→4→8 s（上限 8 s，±20% 抖动）；60 s 内连续 3 次失败 → 状态行「NAS 不可达」并启用 P3 兜底。
- 发送按 40 ms 帧实时发出，不做大突发；`drain` 超时 2 s 视为连接异常并重连；会话内未发出积压 > 1.5 s → 丢弃最旧帧或取消本次会话。
- 会话中断线：本会话作废（不补发），重连后等下一次唤醒；`sid` 单调递增，重连后不复用旧 `sid`。
- `err{bad_token}` / `err{disabled}`：停止快速重连并提示「设备未授权 / 已禁用」（管理页启用或轮换 token 后恢复，重试间隔 ≥30 s）。

### 3.2 唤醒预反馈、oneshot 与诊断上报（b0.4 起）

借鉴原厂 TVS 协议的 `RecognizerStarted{initiator, WakeWordIndices}`、`feedbackMaybeKeyWord → feedbackKeyword` 两级唤醒反馈与前端诊断码，服务端已实现：

- **唤醒预反馈**：服务端收到合法 `wake` 后立即回一帧 `{"t":"partial","sid":<sid>,"wake":true}`（无 `text` 字段），并 `flush`；端侧收到即可白闪/预亮（「已收到唤醒，会话已建立」），不必等 `sp`/流式文本。旧端忽略该帧即可。
- **`wake.src`**：`kws`（唤醒词，默认）/ `tap`（悬浮球/点按）/ `key`（实体键或通知按钮）。仅日志/策略用，服务端不因此改变识别行为。
- **`wake.interrupt`**（可选 bool）：本次唤醒打断了正在播放的提示音/TTS/播报。仅日志用（`session_start.interrupt`）。
- **`wake.ww`**（可选对象 `{start, end}`）：**oneshot 唤醒词+命令连说**。`start`/`end` 为唤醒词在本次会话音频流里的起止采样索引（16 kHz，相对流首样本，非负整数，`end > start`）。端侧从唤醒词起点（或更早的预缓存起点）开始推流，并在 `wake` 里声明唤醒词段；服务端把流最前面的 `(end - start)` 个采样**丢弃**（不进 VAD / 流式 ASR / 两遍缓存，`audio_ms` 不计），只识别其后的命令。上限 10 s（`160000` 采样），超出按 10 s 裁；`ww` 非法（缺字段、非整数、`end <= start`）时忽略且不报错（按未提供处理）。
- **`diag`**（可选对象，`hello` 与 `ping` 均可带）：端侧诊断上报，服务端按白名单取值并存入设备元数据，管理页设备行显示（`mic -46.2 dB · 峰值 -12.1 dB · 丢帧 0 · 削波 0 · kws 21.2 ms · util 42%`）：
  `mic_rms_db`（麦克风 RMS，dBFS）、`mic_peak_db`（峰值，dBFS）、`dropped`（采集丢帧计数）、`clips`（削波计数）、`kws_avg_ms`（端侧 KWS 每帧平均耗时）、`kws_util_pct`（KWS CPU 占比）。只收这 6 个数值键（bool/字符串/NaN 忽略，保留 1 位小数），未知键丢弃。

## 4. 消息一览

| `t` | 方向 | 阶段 | 关键字段 | 说明 |
|---|---|---|---|---|
| `hello` | C→S | 连接 | `proto, device, token, app, diag?` | 客户端版本 `app` 仅日志用；`diag` 可选（b0.4） |
| `hello_ok` | S→C | 连接 | `proto, server, asr, hb` | `hb` 建议心跳秒数（=2） |
| `err` | S→C | 任意 | `code, msg` | 连接级错误，发送后服务端断开（`bad_state` 除外） |
| `wake` | C→S | 会话开始 | `sid, src, interrupt?, ww?` | `src`: `kws`（唤醒词）/ `tap`（悬浮球/点按）/ `key`（实体键）；`ww`：oneshot 唤醒词采样区间 `{start,end}`（b0.4） |
| `end` | C→S | 会话结束 | `sid, reason` | `reason`: `timeout`（LISTEN 到点）/ `max`（16 s 上限）/ `cancel`（用户取消） |
| `partial` | S→C | 会话中 | `sid, text?, sp?, ep?, wake?` | 流式中间结果，可多帧、可为空串；端侧仅用于显示/反馈，不触发执行。`wake:true`（b0.4，无 `text`）表示会话已建立（预反馈），`sp:true` 表示检测到开口（需立即轻反馈），`ep:true` 表示服务端已判端点（见 §5.4） |
| `final` | S→C | 会话结论 | `sid, text, cmd, dsl, risk, score, match, lat` | 命中命令；端侧执行 `dsl` 并回 `ack` |
| `nomatch` | S→C | 会话结论 | `sid, text, reason` | 未命中：`reason` = `no_rule`（有文本无规则） / `no_speech`（无有效语音） |
| `ack` | C→S | 会话收尾 | `sid, cmd, ok, err` | 端侧执行回执（仅针对 `final`） |
| `ping` / `pong` | 双向 | 任意 | `ts, diag?` | 心跳；`ping` 可顺带 `diag`（b0.4，字段同 §3.2） |
| `speak` / `speak_end` | S→C | P4 保留 | `sid, fmt, bytes` | 仅 `tts.enabled=true` 时可能出现；v1 端侧未实现时忽略 |

## 5. 字段定义

### 5.1 `hello`
```json
{"t":"hello","proto":1,"device":"SN-DEMO-0001","token":"0123456789abcdef","app":"b0.4","diag":{"mic_rms_db":-46.2,"mic_peak_db":-12.1,"dropped":0,"clips":0,"kws_avg_ms":21.2,"kws_util_pct":42.0}}
```
- `device`：设备 SN（或任意稳定标识），服务端按它查 token；未登记设备 → `err bad_token`。
- `token`：16 位 hex 共享密钥，配在服务端 `config.json` 与端侧设置页。
- `proto` ≠ 1 → `err bad_proto` 并断开。
- `diag`（可选，b0.4）：端侧诊断，字段与过滤规则见 §3.2；不改变 `hello_ok` 内容。

### 5.2 `hello_ok`
```json
{"t":"hello_ok","proto":1,"server":"b0.4","asr":"streaming-zipformer-zh-int8","hb":2}
```

### 5.3 `wake`
```json
{"t":"wake","sid":17,"src":"kws"}
{"t":"wake","sid":18,"src":"kws","ww":{"start":0,"end":18144}}          // oneshot：前 18144 采样（1134 ms）为唤醒词，服务端裁掉
{"t":"wake","sid":19,"src":"tap","interrupt":true}                     // 点悬浮球打断正在播放的提示音
```
- 端侧发出 `wake` 后可**立即**发送音频帧，无需等待服务端确认；服务端收到后会先回一帧 `partial{wake:true}`（§5.4）。
- `src`：`kws`（默认）/ `tap` / `key`，仅日志与策略用。
- `interrupt`（可选，bool）：本次唤醒是否打断正在播放的声音，仅日志用。
- `ww`（可选，b0.4）：oneshot 唤醒词段 `{start, end}`（16 kHz 采样索引，相对本次流首样本；`start >= 0`、`end > start`）。服务端丢弃流最前面 `(end - start)` 个采样（上限 10 s）。端侧做法建议：常开 1 s 环形预缓存，唤醒命中后从唤醒词起点（或 `wake_time - 1.0 s`）开始推流，`ww.end` 填唤醒词结束位置。
- 若 `ww` 非法（缺字段 / 非整数 / `end <= start`）服务端忽略该字段、不报错、不裁剪。

### 5.4 `partial`
```json
{"t":"partial","sid":17,"wake":true}
{"t":"partial","sid":17,"text":"","sp":true}
{"t":"partial","sid":17,"text":"把屏幕"}
{"t":"partial","sid":17,"text":"把屏幕关掉"}
{"t":"partial","sid":17,"text":"把屏幕关掉","ep":true}
```
- 允许空串或与上一帧相同（端侧自行去重显示）；不触发任何执行。
- `wake`（可选，bool，b0.4）：**唤醒预反馈**。服务端收到合法 `wake` 后立即下发 `{"t":"partial","sid":<sid>,"wake":true}`（无 `text` 字段，每会话一条，先于 `sp`/流式文本）。
  - **端侧行为**：可立即白闪/预亮「会话已建立」，不必等 `sp`。
- `sp`（可选，bool）：**开口信号**。服务端端点在累计到 `min_speech_ms` 语音、首次判定「已开口」时发一条 `partial{sp:true, text:""}`（每会话至多一条，通常早于第一条带文本的 `partial`）；
  - **端侧行为**：立即给轻量反馈（短「嗯/在听」提示音或悬浮灯效脉冲），让用户在说话过程中就知道已被听到，用来填充后续端点等待（约 300 ms）与第二遍识别（约 100–250 ms）的感知空档。
- `ep`（可选，bool）：**端点信号**（D10 两遍识别配套）。服务端检测到语音结束（尾静音到点，或命中提前端点条件，见下）后、**先于** `finish()` 与第二遍离线重识别发一条带 `ep:true` 的 `partial`（`text` 为当前第一遍流式文本，可为空串，可能与上一条相同）；
  - **端侧行为**：收到 `ep:true` 立即给「已说完、处理中」的即时反馈（短提示音/灯效），并继续等待该会话的 `final` / `nomatch`（第二遍识别通常再需 100–250 ms）；随后按 §7 执行并播结果音（成功/失败/未命中各有区分音）。
  - 端侧窗口到点主动发 `end` 触发的冲刷不走 `ep` 流程（服务端直接回 `final` / `nomatch`）。
- **自适应提前端点**（服务端行为，可配置）：当尾静音累计 ≥ `vad.early_silence_ms`（默认 160 ms，通常需 300 ms）且当前流式文本已是「精确唯一、且不是任何更长说法前缀」的命令说法（如「息屏」「打开设置」；「确认」「关机」类前缀不提前）时，立即判端点并发 `ep`，可省约 140 ms。此时 `lat.ep` 记录实际等待值（约 160–200 ms）。可在 `config.json` 设 `vad.early_enabled=false` 关闭。

### 5.5 `final`
```json
{"t":"final","sid":17,"text":"把屏幕关掉","cmd":"screen_off","dsl":["screen.off"],"risk":"safe","score":0.92,"match":"exact","lat":{"ep":290,"asr":110,"nlu":2,"total":402}}
```
| 字段 | 说明 |
|---|---|
| `text` | ASR 最终文本 |
| `cmd` | B 的命令 id（来自服务端的 B 版 `commands.json`，见方案 §5.1） |
| `dsl` | B 自有 DSL 的动作列表（字符串数组，可空；按顺序执行，遇失败即停；见方案 §5.2） |
| `risk` | `safe` / `confirm`；`confirm` 时端侧进入 8 s CONFIRM 窗口，窗口内收到 `cmd=confirm_yes` 才执行挂起命令（见 §7） |
| `score` | 0–1，规则匹配置信度（槽位/精确=1.0，包含按长度比，模糊递减；同音兜底 0.93/0.90/0.86/0.83） |
| `match` | `pattern` / `exact` / `contains` / `homophone` / `fuzzy` |
| `lat` | 服务端各阶段耗时 ms（仅诊断）：`ep` 端点尾静音等待毫秒（`end` 冲刷时为 0）；`asr` 第二遍离线识别耗时（未启用两遍/未用时为 0，第一遍流式耗时不单独计）；`nlu` 规则匹配耗时；`total` = `ep + asr + nlu`（「说完话 → final」的估计服务端耗时） |

### 5.6 `nomatch`
```json
{"t":"nomatch","sid":17,"text":"今天天气不错","reason":"no_rule"}
```

### 5.7 `end`
```json
{"t":"end","sid":17,"reason":"timeout"}
```
- 服务端收到 `end` 时：若本会话已积累有效文本→立即回 `final`/`nomatch`（若之前未回）；随后关闭会话。`end` 之后的音频帧丢弃。
- `end.reason == "cancel"`：服务端直接丢弃会话，不回任何结论（端侧已自行回到 IDLE）。
- `nomatch` 可附带与 `final` 同结构的 `lat`（诊断用，旧端忽略）。`final` / `nomatch` 一到达即表示本会话结论已出，服务端之后忽略该会话音频帧。
- 服务端实现的 `hello_ok` 额外带 `"two_pass": bool`（是否启用两遍识别），仅用于端侧状态行与排查。

### 5.8 `ack`
```json
{"t":"ack","sid":17,"cmd":"screen_off","ok":true,"err":""}
```
- 每个 `final` 且 `dsl` 非空的都必须回一次 `ack`（`risk=confirm` 的 `shutdown` 在用户确认并执行后回）。`dsl` 为空且 `cmd` 为 `confirm_yes` 时可不回。
- 端侧失败时 `ok=false`，`err` 用短码：`perm`（权限/能力不足）、`unknown_verb`（不支持的动词）、`exec_fail`、`timeout`。

### 5.9 `err`
```json
{"t":"err","code":"bad_token","msg":"device token mismatch"}
```
| `code` | 场景 | 服务端行为 |
|---|---|---|
| `bad_proto` | `proto` 非 1 | 断开 |
| `bad_token` | 设备未登记、token 不符或已被轮换 | 断开 |
| `disabled` | 设备已被管理页禁用 / 删除 | 断开；端侧应停止快速重连并提示未授权 |
| `bad_frame` | 帧长非法 / JSON 无法解析 | 断开 |
| `busy` | 服务端会话已满（预留） | 断开 |
| `bad_state` | 顺序错误（如未 hello 即 wake、无会话时 ack） | 不致命，忽略该帧；连续 3 次则断开 |
| `internal` | 服务端内部异常 | 断开 |

## 6. 典型时序

**命中（近场，一次唤醒一句）**
```
C→S  hello            {"t":"hello",...}
S→C  hello_ok         {"t":"hello_ok",...}
C→S  wake             {"t":"wake","sid":17,"src":"kws"}
S→C  partial          {"t":"partial","sid":17,"wake":true}                   ← 预反馈：会话已建立（b0.4）
C→S  [0x02 PCM 40ms] × N        ← 边采边发
S→C  partial          {"t":"partial","sid":17,"text":"把屏幕"}
S→C  partial          {"t":"partial","sid":17,"text":"把屏幕关掉"}
S→C  final            {"t":"final","sid":17,"text":"把屏幕关掉","cmd":"screen_off","dsl":["screen.off"],...}
C→S  ack              {"t":"ack","sid":17,"cmd":"screen_off","ok":true,"err":""}
```

**未命中**：同上去掉 `final`，为
```
S→C  nomatch          {"t":"nomatch","sid":17,"text":"今天天气不错","reason":"no_rule"}
```
端侧播「没听懂」提示音后回 IDLE，无需 `ack`。

**两遍识别（D10）：端侧先反馈**
```
C→S  wake             {"t":"wake","sid":17,"src":"kws"}
S→C  partial          {"t":"partial","sid":17,"wake":true}                   ← 预反馈（b0.4）
C→S  [0x02 PCM 40ms] × N        ← 边采边发
S→C  partial          {"t":"partial","sid":17,"text":"","sp":true}           ← 开口：端侧轻反馈「在听」
S→C  partial          {"t":"partial","sid":17,"text":"把屏幕"}
S→C  partial          {"t":"partial","sid":17,"text":"把屏幕关掉"}
S→C  partial          {"t":"partial","sid":17,"text":"把屏幕关掉","ep":true}   ← 端点：端侧反馈「已说完/处理中」
   （服务端先把 ep 写入并 flush，再在后台线程做 finish + 第二遍离线重识别 + NLU，约 100–250 ms；期间事件循环仍能回 pong / 收帧 / 服务其他设备）
S→C  final            {"t":"final","sid":17,"text":"把屏幕关掉","cmd":"screen_off","dsl":["screen.off"],"lat":{"ep":320,"asr":140,"nlu":1,"total":461}}
C→S  ack              {"t":"ack","sid":17,"cmd":"screen_off","ok":true,"err":""}
```

**oneshot：唤醒词 + 命令一口气连说（b0.4）**
```
（端侧常开 1 s 预缓存；KWS 命中「龙猫龙猫」时记录唤醒词起止采样）
C→S  wake             {"t":"wake","sid":18,"src":"kws","ww":{"start":0,"end":18144}}
S→C  partial          {"t":"partial","sid":18,"wake":true}
C→S  [0x02 PCM 40ms] × N        ← 从唤醒词起点开始推流：前 18144 采样是唤醒词（服务端裁掉），之后是「回桌面」
S→C  partial          {"t":"partial","sid":18,"text":"","sp":true}           ← 裁剪结束、命令开口
S→C  partial          {"t":"partial","sid":18,"text":"回桌面","ep":true}
S→C  final            {"t":"final","sid":18,"text":"回桌面。","cmd":"home","dsl":["home"],"match":"exact","score":1.0,...}
C→S  ack              {"t":"ack","sid":18,"cmd":"home","ok":true,"err":""}
```

**反馈分层（客户端建议实现，让不可压缩的等待「有回应」）**
| 时刻 | 服务端信号 | 端侧反馈（建议） |
|---|---|---|
| 唤醒命中 | `partial{wake:true}`（预反馈）+ 端侧本地 | 唤醒音 / 灯效（已有）；收到 `wake:true` 可白闪/预亮 |
| 开口说话 | `partial{sp:true}` | 极轻「在听」提示（短 tick 或呼吸灯） |
| 说完（端点） | `partial{ep:true}` | 「已说完，处理中」短音；不等第二遍结果 |
| 结论命中 | `final` | 执行后成功/失败音（`dsl` 执行结果决定） |
| 未命中/超时 | `nomatch` / 端侧窗口到点 | 「没听懂」提示音 |
| 执行较慢（如启动 App） | —（端侧本地） | 命中瞬间先给「收到」轻提示，完成后再给成功/失败音 |

**端侧窗口先到点（NAS 仍在识别）**
```
C→S  end              {"t":"end","sid":17,"reason":"timeout"}
S→C  final | nomatch  （服务端冲刷尾块后给结论；若 300 ms 内无结论则服务端回 nomatch no_speech）
```

**断线重连**
```
（心跳 6 s 超时）→ 关闭 socket → 1 s 后重连 → hello → 若仍在 LISTEN 窗口内且本会话未超 16 s：
新起 sid=18 重新 wake 并只补发环形缓冲中的尾段（≤1.5 s）；否则放弃本句
```

## 7. 端侧行为规则（强制执行）

1. 收到 `partial`：仅用于显示/反馈（可忽略）；收到 `partial{wake:true}`（b0.4）：可立即白闪/预亮「会话已建立」，不要当文本处理（该帧无 `text`）；收到 `partial{sp:true}`：立即轻量反馈「在听」（短音/灯效，不阻塞）；收到 `partial{ep:true}`：立即反馈「已说完、处理中」（D10），继续等 `final`/`nomatch`。
2. 收到 `final`：`dsl` 非空 → 逐条执行；成功后 `Beep.ok()`、失败 `Beep.err()`，并回 `ack`。`dsl` 为空 → 不执行，按 `cmd` 走端侧内建逻辑（`confirm_yes` 用于确认窗口；无挂起确认时忽略）。
3. `final` 的 `risk == "confirm"`：不立即执行，先进入 **CONFIRM 状态**（8 s）。窗口内只接受同一会话后续或新唤醒的 `cmd == "confirm_yes"`（`dsl` 为空）才执行先前挂起的 `dsl`；窗口内其他 `final` 一律忽略并播提示音；窗口超时清除挂起命令。
4. 收到 `nomatch`：播「未命中/没听懂」提示音（`Beep.err()` 或专用音），回 IDLE。
5. 收到 `err` 或连接断开：若在会话中，结束会话并播「网络异常」提示音；60 s 内连续 3 次连接失败 → 状态行显示「NAS 不可达」，若已启用兜底（P3）则启用本地兜底词表。收到 `err{bad_token|disabled}` 时不要按 1–8 s 快速重试：进入「未授权 / 已禁用」状态并提示用户（管理页添加/启用/轮换 token 后再恢复），重试间隔 ≥30 s。
6. 端侧只信任并执行 `dsl`（B 自有 DSL 解释器），不信任 `cmd` 对应的本地动作表；遇到未知动词或参数按 `ack ok=false, err=unknown_verb` 回执并 `Beep.err()`。

## 8. 版本与兼容

- `proto` 只在有不兼容变更时递增（v1 → v2 需双端同时升级；v1 阶段服务端可同时监听向后兼容逻辑）。
- 新增字段：旧实现必须忽略未知字段；新增 `t` 值：旧实现忽略未知 `t` 并记日志（不答 `err`）。
- `hello_ok.asr` 仅供端侧状态行展示与排查；端侧不依赖模型名。
- b0.4 全部为向后兼容追加：`wake.ww` / `wake.interrupt` / `wake.src=key` / `hello|ping.diag` / 服务端 `partial{wake:true}`。旧端不发 `ww` 时服务端按「整段都是命令」处理（行为与 b0.3 一致）；旧端忽略 `partial{wake:true}` 即可。`partial{wake:true}` 没有 `text` 字段，端侧解析时按可选处理（不要用 `m["text"]` 硬取）。

## 9. 安全

- 仅面向局域网：服务端 `docker-compose` 用 `ports: 8765:8765` 绑定内网，不暴露公网；路由器不做端口映射。
- 鉴权：`hello.token` 白名单（按设备 SN）；错误 token 直接断开并记日志（含来源 IP）。
- 管理面（L1，b0.3）：独立端口 8767 的 HTTP 管理页 + 设备注册表 `data/devices.json`（首次由 `config.json` 的 `devices` 导入，之后以注册表为准）；`admin.password` 非空才监听；接口需请求头 `X-Admin-Password`（常量时间比较）；禁用 / 轮换 token / 删除立即踢掉在线连接。同样只面向局域网，不做公网映射。
- 诊断上报（b0.4）：`hello` / `ping` 的 `diag` 只接受 6 个白名单数值字段（§3.2），存入服务端内存中的设备元数据，管理页只读展示，不落盘、不回显给其他设备。
- 鉴权失败限速由端侧与本机防火墙承担；如需更强隔离可只监听内网网卡（`admin.host` / `server.host` 填 NAS 的 LAN IP）。
- 明文传输：v1 不做 TLS（省去设备端证书管理）；如后续需要，升级为 `proto=2` 的 TLS 端口。
- 隐私：音频仅在会话期内传输；`config.json` 的 `"save_audio": false` 为默认，开启后仅按会话落盘便于调参。

## 10. 完整示例（成功一例，端侧抓包视角）

```
→ hello        {"t":"hello","proto":1,"device":"SN-DEMO-0001","token":"0123456789abcdef","app":"b0.4","diag":{"mic_rms_db":-46.2,"kws_avg_ms":21.2}}
← hello_ok     {"t":"hello_ok","proto":1,"server":"b0.4","asr":"streaming-zipformer-zh-int8","hb":2}
→ wake         {"t":"wake","sid":17,"src":"kws"}
← partial      {"t":"partial","sid":17,"wake":true}
→ PCM × 22     （22 × 40 ms ≈ 0.88 s 语音）
← partial      {"t":"partial","sid":17,"text":"","sp":true}
← partial      {"t":"partial","sid":17,"text":"息屏"}
← partial      {"t":"partial","sid":17,"text":"息屏","ep":true}
← final        {"t":"final","sid":17,"text":"息屏。","cmd":"screen_off","dsl":["screen.off"],"risk":"safe","score":1.0,"match":"exact","lat":{"ep":160,"asr":95,"nlu":2,"total":257}}
→ ack          {"t":"ack","sid":17,"cmd":"screen_off","ok":true,"err":""}
```
