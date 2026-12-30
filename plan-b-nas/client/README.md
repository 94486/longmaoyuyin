# plan-b-nas/client —— 叮当端 B App（规划，P0 起实现）

「龙猫语音助手 · NAS 版」：端侧只做**唤醒门控、音频上行、执行、兜底**，识别与理解交给 NAS。**独立 APK**，与 `com.local.dingvoice`（方案 A）不同包名、不同签名、不同进程，可同机并存。

## 包与构建

| 项 | 取值 |
|---|---|
| 包名 / 显示名 | `com.local.dingvoice.nas` / 「龙猫语音助手 · NAS 版」 |
| 版本 | `b0.1` 起（versionCode 自 1） |
| 签名 | 独立 `dv-nas.jks`（不与 A 的 `dv.jks` 共用） |
| 构建 | 从 A 复制 `build.sh` 改造（aapt/javac/dx/zipalign/apksigner，无 Gradle）；仅 `armeabi-v7a`；工具链默认取原工作区 `.tools`，`DV_TOOLS` 可覆盖 |
| 目标设备 | Android 8.1 / API 27 / `armeabi-v7a` / 已 root（root 仅「完整能力」需要） |

## 规划目录（P0 落地）

```
client/
├── AndroidManifest.xml            # package com.local.dingvoice.nas；同 A 的权限/前台服务/BootReceiver
├── build.sh
├── dv-nas.jks                     # 独立签名（storepass/keypass 自定）
├── res/                           # 图标、布局（独立资源；可参考 A 的图标生成脚本）
├── assets/
│   ├── commands.json              # B 版命令表只读副本（UI 展示；执行以 NAS 下发 dsl 为准）
│   └── model/ keywords.txt        # B 唤醒模型与词表（由 P0 选型决定；兜底 6 词在 P3 补）
└── src/com/local/dingvoice/nas/
    ├── MainActivity.java          # 状态行（NAS 连接/最近识别/最近结果）、配置（host/port/token）、引导卡、连接测试
    ├── VoiceService.java          # 前台服务：AudioSource → 唤醒门控 → LISTEN 窗口 → NetClient 上行 → 执行
    ├── NetClient.java             # 【B 新增】TCP 长连接、协议 v1 帧、心跳、退避重连、环形缓冲补发
    ├── KwsEngine.java             # B 自有唤醒引擎（P0 选型）：在线仅认唤醒词，离线兜底时加 6 词
    ├── AudioSource.java           # 起步可参考 A（16 kHz + 峰值 AGC）；B 可独立调参或替换
    ├── CommandExecutor.java       # B 自有 DSL 解释器（执行 NAS 下发的 dsl；含 B 新增参数化动词；confirm 由端侧强制）
    ├── Root.java / LockAdmin.java / Caps.java / Prefs.java / Logs.java / Beep.java
    ├── FloatingMic.java           # 起步可参考 A：点悬浮球进入聆听
    └── BootReceiver.java
```

## 关键设计（详见 `../../docs/scheme-b-nas.md` §3）

- **唤醒门控**：端侧唤醒引擎由 B 自行选型（候选：sherpa KWS / openWakeWord / Porcupine；词表、阈值、束宽在 B 内重新标定，不继承 A 的 4.0 / 0.03）；**唤醒词定为「龙猫龙猫」（D8）**。待机**不上传任何音频**。
- **LISTEN**：唤醒后 8 s 窗口（说话延长至 16 s，起步值，B 可调），边采边以 40 ms（1280 B）PCM 帧上行；同时发送 `wake{sid}`；窗口到点发 `end`。
- **原厂借鉴要点（b0.4 协议 / A v2.5 已落地，B App 直接照此实现）**：① `wake` 可带 `ww:{start,end}` 实现 oneshot——端侧常开 1 s 环形预缓存，唤醒命中后从唤醒词起点推流并在 `wake` 里声明唤醒词段（服务端裁掉，ASR 只看到命令）；② 收到服务端 `partial{wake:true}`（无 `text` 字段）立即白闪/预亮「会话已建立」；③ `hello` 与 `ping` 顺带 `diag{mic_rms_db, mic_peak_db, dropped, clips, kws_avg_ms, kws_util_pct}` 上报端侧诊断，管理页设备行可见；④ `wake.src` 填 `kws`/`tap`/`key`，打断播报时带 `interrupt:true`；⑤ 端侧交互可直接复用 A v2.5 的：唤醒应答音 3 变体随机不重复（wake1/2/3）、LISTEN 4 s 未开口轻提示（prompt 音 + 琥珀环）、IDLE 态提示音播放期间屏蔽 KWS（`Beep.busy()`）、唤醒音窗口 450 ms 防回响、麦克风健康自检（`mic_silent`/`mic_clip`）、唤醒后 500 ms 回溯重放（每帧最多补喂 2 帧防录音缓冲溢出）、KWS 通道 +3 dB 独立增益（见 `../../docs/original-voice-analysis.md` §6）。
- **端点反馈（D10，端侧先反馈）**：收到服务端 `partial{ep:true}`（已判端点、正在做第二遍识别）立即播「听到了」即时反馈音（建议新增一枚轻短音效，如 `heard`），让等待感被吸收；随后收到 `final`/`nomatch` 再按结果播成功/失败/未命中音。**该音效在端点后播放，不会进入已上行音频**。
- **执行**：只执行 `final.dsl`（逐条、遇失败即停），结果回 `ack`；`risk=confirm` 的 `final` 进入 8 s CONFIRM 窗口，期间仅接受 `confirm_yes`（`dsl` 为空；无挂起确认时忽略）。
- **B 自有指令集与 DSL（D9）**：沿用 `docs/scheme-b-nas.md` §5.1 草案（21 条 / 225 说法，`reboot` 暂不启用：`volume_set`、`brightness_set` 参数化，`volume.mute`、`back`、`cancel`、`listen_again`、`wait`、`keyevent` 等 B 动词）；端侧执行器实现 B 动词集，以 NAS 下发的 `dsl` 为准，未知动词/参数回 `ack ok=false, err=unknown_verb`。
- **不做 TTS（D11）**：`speak`/`speak_end` 忽略。
- **网络**：`TCP_NODELAY`、心跳 2 s（6 s 判死）、退避重连 1→2→4→8 s、会话内 1.5 s 环形缓冲；`WifiLock(WIFI_MODE_FULL_HIGH_PERF)` + 前台服务 + 电池白名单。
- **传输层稳定性（b0.3，必须遵守协议 §3.1）**：独立读循环（不因执行/UI 阻塞，收到 `ping` 立即回 `pong`）；每 2 s 主动 `ping`、6 s 无任何入帧判死；重连退避 1→2→4→8 s（±20% 抖动）；发送 `drain` 超时 2 s 视为连接异常、会话内积压 >1.5 s 丢弃；断开即作废本会话、不跨会话补发；`err{bad_token|disabled}` → 停止快速重连并提示「设备未授权 / 已禁用」（≥30 s 后再试）。参考实现见 `../server/tests/net_stability.py` 的 `Client`。
- **配对 / 配置**：服务端启用 L1 管理页后，在 `http://<nas-ip>:8767/` 添加设备（SN + 备注）会一次性显示 16 位 token，填入端侧设置页即可；不做自动发现，手动填 NAS IP:8765。
- **兜底（P3）**：心跳断开 > 1 s 时临时启用 KWS 的 6 条本地兜底词：`screen_off / vol_up / vol_down / mute / home / play_pause`（B 可自定增删）；恢复后自动撤回，仅保留唤醒词。P0 阶段离线只播「NAS 未连接」提示音。
- **配置（Prefs）**：`nas_host`、`nas_port`(8765)、`nas_token`、`nas_auto_fallback`(true)；在引导卡/设置区填写，「连接测试」= 发 `hello` 看 `hello_ok`。
- **UI 精简**：相比 A 去掉「命令说法学习」等说明性长文，突出 NAS 连接状态、最近识别文本（核对 ASR 效果）、最近命令与结果；引导卡 4 项：录音权限 / 悬浮窗 / 电池白名单 / Root（可选）。

## 与 A 的关系

- 起步代码可从 A 复制，但复制后在 B 目录内**独立维护**（不共享工程、不共享 APK）；A 的改动不会自动进入 B，B 可自由改写、替换或弃用任何模块。
- 同一时刻只有一个 App 占用麦克风：两个 App 都装时，用哪个就启动哪个的前台服务。
- **不共用**：模型与参数、指令集、命令表、DSL 动词集均为 B 自有（见 `docs/scheme-b-nas.md` §5、§12），不要求与 A 对齐；两套方案后续可各自独立演进。
