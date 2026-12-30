# 叮当语音控制 App — 模型选型与 App 规划

- 日期：2026-12-29
- 目标设备：aiv8167sm3_bsp（MT8167，四核 Cortex-A35，1GB RAM，无 NPU），Android 8.1 / API 27，1280×800@213dpi
- 目标：本地离线，固定命令词控制（关机、息屏、播放、上一首、下一首、音量、亮度、打开应用）
- 原则：不追求通用语音助手；v1 采用常驻唤醒词「龙猫龙猫」+ 点悬浮球兜底，模型常驻但力求小内存低 CPU（目标 PSS ≤40MB、单核 ≤8%，以实测为准）；保留关闭常驻的开关

---

## 1. 设备约束与待确认项

| 项目 | 已知 / 状态 |
|---|---|
| SoC / 内存 | MT8167 四核 A35，1GB RAM（v4.5 定版时 MemAvailable 约 570~750MB） |
| 系统 | Android 8.1（API 27），无 NPU |
| ABI | **待确认**：`getprop ro.product.cpu.abi` / `ro.product.cpu.abilist`（决定打包 v7a 还是 arm64-v8a） |
| 麦克风 | **待确认**：`AudioRecord` 16k 单声道能否采集、有几个设备、底噪水平 |
| 电源键 / 媒体键 / 亮度 | 已有验证通道（见 §5.4） |
| 原厂语音 | TVS 语音已卸载，备份在 `tvs_apps_backup.tar`，不依赖 |

---

## 2. 模型选型

### 2.1 主选：sherpa-onnx KWS（固定命令词）

| 项 | 内容 |
|---|---|
| 识别模型 | `sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01`（3.3M 参数，中文） |
| 模型文件 | `encoder/chunk-16-left-64.int8.onnx`、`decoder-…int8.onnx`、`joiner-…int8.onnx`、`tokens.txt`（int8 三件套） |
| 下载地址 | `https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01.tar.bz2` |
| 体积 | 归档约 18MB（含 fp32+int8）；**只取 int8 预计 8~15MB**，解包后以实测为准 |
| 运行时 | sherpa-onnx Android v1.12.27（或同期 1.12.x）的 JNI（`libsherpa-onnx-jni.so`）+ Java 类（AAR/classes.jar）；**只打设备对应 ABI** |
| 许可 | sherpa-onnx Apache-2.0；模型卡声明 Apache-2.0（训练集 WenetSpeech 有学术许可，自用无碍，若商用需复核） |
| 关键词方式 | 关键词表 `keywords.txt`，带声调拼音逐 token 写，由 `sherpa-onnx-cli text2token --tokens tokens.txt --tokens-type ppinyin` 生成；**换词不用重训模型** |
| 优点 | 模型小、CPU 低、流式逐帧（延迟低）、完全离线 |
| 已知风险 | 关键词是拼音拼接，不是逐词训练；**任意自定义短语的命中率/误唤醒率必须实测**（官方示例只覆盖少数唤醒词） |

### 2.2 回退方案（同一个音频管线与执行层，只换识别引擎）

| 方案 | 模型 | 体积（int8） | 何时启用 |
|---|---|---|---|
| B1：小型流式 CTC ASR | `sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01` | 单文件约 26MB + tokens | KWS 关键词命中率不达标时；识别整句后做关键词/拼音模糊匹配 |
| B2：14M 流式 Transducer | `sherpa-onnx-streaming-zipformer-zh-14M-2023-02-23` | encoder 21.6 + decoder 1.9 + joiner 1.8 ≈ 25MB | 同上，偏实时出字 |
| B3：PocketSphinx 语法 | 中文声学 + 语法文件 | 约 10~20MB | 仅当上面都跑不动时的兜底（准确率最差） |

### 2.3 不采用

- 通用大模型 ASR / SenseVoice / Paraformer：上百 MB、内存和 CPU 超出 A35 能力
- 云端 ASR：与「本地」目标冲突（以后可做可选混合）
- 常驻唤醒词 + 完整 ASR：多一级模型、多常驻 CPU，v1 不做

### 2.4 判定门槛（Gate 1，M0 阶段先做）

用 PC 端 sherpa-onnx 跑合成/录制的全部关键词 wav（唤醒词「龙猫龙猫」+ 16 条命令，每条 3 个不同音色/语速），要求：

- 安静环境关键词命中率 ≥ 85%，误触发不高于每 10 分钟 1 次
- 不达标 → 换 B1/B2，或精简关键词表；**不带着不确定的关键词表上设备**

---

## 3. 指令词表（v1，共 17 条：1 唤醒词 + 16 条命令，每个动作先只配 1 个关键词）

| id | 关键词（显示） | 动作 | 备注 |
|---|---|---|---|
| `wake` | 龙猫龙猫 | 唤醒，开启 6 秒命令窗口 | **v1 常驻监听**；四字叠词，误唤醒比「叮当」低 |
| `shutdown` | 关机 | 进入确认态（6 秒内等下一句） | 不直接执行 |
| `confirm_shutdown` | 确认关机 | 执行关机 | 超时或任何其他词 → 取消 |
| `screen_off` | 息屏 | 息屏 | |
| `play_pause` | 播放 | 播放/暂停切换 | 与「暂停」同一键码 |
| `next` | 下一首 | 下一首 | |
| `prev` | 上一首 | 上一首 | |
| `vol_up` | 音量加 | 媒体音量 +1 档 | |
| `vol_down` | 音量减 | 媒体音量 −1 档 | |
| `mute` | 静音 | 媒体音量归零 | |
| `bright_up` | 亮一点 | 亮度 +25（上限 255） | 下限 10 |
| `bright_down` | 暗一点 | 亮度 −25 | |
| `home` | 回桌面 | HOME 键 | |
| `open_settings` | 打开设置 | 启动系统设置 | |
| `open_music` | 打开音乐 | `github.paroj.dsub2000`（Dsub2000） | 已确认包名 |
| `open_cast` | 打开投屏 | `com.weenas.castbay`（映湾投屏） | 已确认包名 |
| `open_tomato` | 番茄时钟 | `org.nsh07.pomodoro`（Tomato，`/.MainActivity`） | 已确认包名 |

约定：
- 每条关键词对应 `keywords.txt` 一行（如 `l óng m āo l óng m āo @wake`，实际由 text2token 生成），`commands.json` 维护 id → 动作/参数（应用启动项写包名）
- 别名（「关屏」「小点声」「打开Dsub」等）测完误触发率后再加
- 命令窗口 6 秒：命中 `wake` 开始计时，期间再喊 `龙猫龙猫` 会刷新窗口；窗口结束回到只听唤醒词

---

## 4. 关键设计决策

1. **独立 App，不与既有工具工程合并**：包名 `com.local.dingvoice`，名「叮当语音」。避免把 JNI/大模型带进主打稳定性的常驻工具进程；复用已验证的实现思路（root 命令、媒体键派发、584/582 注入、withEndAction 收尾等），代码独立。
2. **触发方式（v1 同时具备，主触发为常驻唤醒词）**：
   - **常驻唤醒词「龙猫龙猫」**：KWS 只加载一份模型，关键词表里同时包含 `wake` 和全部命令词；**由软件状态机门控**——IDLE 态下只认 `wake`，命中后开启 6 秒命令窗口，窗口内才响应命令词（这样避免了运行时换词表的复杂度，也不会多占一份模型内存；IDLE 时即便电视声里冒出「关机」被 KWS 命中，也只会被直接丢弃、不执行动作）
   - **点悬浮球直说**：兜底与快速入口；点一下直接进入 6 秒命令窗口，未命中自动退出
3. **目标 SDK 27 / 最低 26**，沿用既有无 Gradle 构建方式（aapt + javac + dx + zipalign + apksigner）
4. **录音源** `VOICE_RECOGNITION`，16k / 单声道 / PCM16，独立线程按 ~100ms 块喂给识别器（`THREAD_PRIORITY_URGENT_AUDIO`）；**常驻录音与媒体播放共存**需要在 M2 实测（`AudioRecord` 初始化失败自动重试，必要时回退 `MIC` 源）
5. **关机必须二次确认**：关键词两步 + 蜂鸣提示，不弹系统对话框（避免残留窗口问题）
6. **反馈用 ToneGenerator 蜂鸣**（命中一声、确认态两声、失败低音），不做 TTS
7. **无网络权限**，模型和词表全部随 APK 或 `/data` 本地存放
8. **常驻唤醒可一键关闭**：MainActivity 开关 + 长按悬浮球；关闭后进入点按模式，CPU 归零，用于 CPU/发热实测超标时的降级

---

## 5. App 规划

### 5.1 包与目录

```
plan-a-ondevice/
  AndroidManifest.xml
  res/                         # 简单图标、布局
  assets/model/                # tokens.txt + 3 个 int8 onnx + keywords.txt + commands.json
  libs/<abi>/                  # libsherpa-onnx-jni.so 等（从官方 android 包取，只放设备 ABI）
  third_party/sherpa-onnx/     # sherpa-onnx.jar（AAR 里 classes.jar）、LICENSE、版本记录
  src/com/local/dingvoice/
    MainActivity.java
    VoiceService.java
    FloatingMic.java
    BootReceiver.java
    AudioSource.java
    Recognizer.java            # 接口：resetKeywords / accept / release
    KwsRecognizer.java         # sherpa-onnx KeywordSpotter 封装
    AsrRecognizer.java         # 回退用（M0 门槛不过才写）
    KeywordTable.java
    CommandExecutor.java
    Root.java
    Beep.java
    Prefs.java
    Logs.java
  build.sh
  dv.jks
```

### 5.2 组件职责

| 组件 | 职责 | 备注 |
|---|---|---|
| `VoiceService` | 前台服务，持有音频线程、识别器、状态机（IDLE / LISTEN / CONFIRM）、6 秒窗口倒计时；`START_STICKY` | 常驻唤醒开启时音频线程与模型常驻 |
| `AudioSource` | 打开 `AudioRecord`，读 PCM16 → float[]；处理占用/初始化失败重试 | 先做简单能量阈值（低于阈值不喂模型）省 CPU |
| `Recognizer` / `KwsRecognizer` | 加载模型、设置关键词表、`accept` 流式音频、返回 `(keyword, score)` | 阈值、keywordsScore 可调；结果写入 `Logs` |
| `KeywordTable` | 启动时把 assets 里的模型拷到 `filesDir/model/`；读 `keywords.txt` + `commands.json` | 模型拷一次，带版本号 |
| `CommandExecutor` | id → 动作；包含关机确认状态机、权限检查、root 调用 | 每条动作带返回值，失败给低音蜂鸣 |
| `FloatingMic` | 悬浮球（`TYPE_APPLICATION_OVERLAY`），可拖动、贴边；显示 待命/聆听/命中/确认 四种状态和 6s 倒计时 | 点击 = 开始聆听；再点 = 取消 |
| `MainActivity` | 状态页、开关、指令表、调试日志页 | 见 5.5 |
| `BootReceiver` | 开机启动服务（`startForegroundService`） | 需 `RECEIVE_BOOT_COMPLETED` |
| `Root` | 异步执行 `su -c`，带超时；检测 root 可用性 | 复用既有 RootShell 经验，代码独立 |
| `Beep` | `ToneGenerator` 短提示音 | 音量走通知流，短促 |

### 5.3 流程

**常驻唤醒（v1 默认，主流程）**
```
服务启动 → AudioRecord 常驻、KWS 加载全部关键词、状态 = IDLE
  → IDLE：只认 wake（龙猫龙猫）。其他关键词命中 → 丢弃（仅写调试日志）
  → 命中 wake：蜂鸣 + 状态 = LISTEN，6s 窗口，悬浮球蓝色倒计时
      → 窗口内命中命令 → 执行动作；shutdown 进入 CONFIRM（再 6s 只认「确认关机」）
      → 窗口内再喊「龙猫龙猫」→ 窗口刷新为 6s
      → 6s 超时 / 命令执行完 → 回 IDLE
```

**点悬浮球（兜底入口）**
```
点悬浮球 → 直接进入 LISTEN（6s 窗口，等同命中 wake）；再点一次 → 立即回 IDLE
常驻唤醒关闭后：不录音、不跑模型，仅点悬浮球才临时开 6s 窗口，空闲 30s 释放模型
```

### 5.4 执行层实现（均为已在本机验证或标准 API）

| 动作 | 实现 | 权限 / 备注 |
|---|---|---|
| 关机 | `su -c reboot -p` | 需 root；确认态超时 6s |
| 息屏 | `su -c input keyevent 26`（或直接发 `sendevent` 582） | 需 root；500ms 内生效 |
| 播放/暂停、上一首、下一首 | `AudioManager.dispatchMediaKeyEvent`（85 / 87 / 88） | 免权限，既有工程已实测毫秒级 |
| 音量加/减、静音 | `adjustStreamVolume(STREAM_MUSIC, …)` / `setStreamVolume(…, 0)` | 普通权限能力 |
| 亮度 | 先确保 `SCREEN_BRIGHTNESS_MODE=MANUAL`，再 `putInt(SCREEN_BRIGHTNESS, v)` | 需 `WRITE_SETTINGS`，首次跳设置页授权 |
| 打开应用 / 回桌面 | `getLaunchIntentForPackage` + `startActivity(NEW_TASK)`；回桌面用 `Intent.ACTION_MAIN + CATEGORY_HOME` 或 `su -c input keyevent 3` | 包名表：音乐 `github.paroj.dsub2000`、投屏 `com.weenas.castbay`、番茄时钟 `org.nsh07.pomodoro`（均已在设备包列表中核对）；启动前 `getLaunchIntentForPackage` 为空则低音提示 |
| 反馈 | `ToneGenerator` 短音 | 不引入 TTS |

### 5.5 界面

- **MainActivity**：状态卡（服务 / 模型 / 录音权限 / 悬浮窗权限 / 写设置权限 / root）、两个开关（**常驻唤醒词-默认开**、悬浮球-默认开）、指令表（17 条：关键词、动作/包名、启用勾选）、调试页（最近 30 条 `时间 状态 命中词 分数 延迟 结果`、实时电平条、`重新加载模型`、`测试提示音`、阈值滑块）
- **悬浮球**：44dp 圆点，默认贴右侧；待命灰、聆听蓝（环形倒计时）、命中绿、确认关机红；长按打开 MainActivity
- 不做复杂动画；本 App 不用 `withEndAction` 摘窗（无此必要），悬浮球按需 `addView/removeView` 或常驻一个不可触摸小窗

### 5.6 权限

```xml
RECORD_AUDIO, FOREGROUND_SERVICE, RECEIVE_BOOT_COMPLETED,
SYSTEM_ALERT_WINDOW, WRITE_SETTINGS, WAKE_LOCK
```
安装后一次性：`pm grant com.local.dingvoice android.permission.RECORD_AUDIO`、`appops set com.local.dingvoice SYSTEM_ALERT_WINDOW allow`、`appops set … WRITE_SETTINGS allow`（root 下也可由 App 自己调 `su` 设置）。

### 5.7 构建管线（沿用既有无 Gradle 方式，需补 3 处）

1. `aapt package` 加 `-A assets` 把模型打进 APK（onnx 可用 `-0 onnx` 不压缩，减少安装后拷贝时间）
2. 解包 `sherpa-onnx-v1.12.27-android.tar.bz2` 取 `jniLibs/<abi>/*.so` → 放 `libs/<abi>/`；构建时用 `zip` 以 **Stored（不压缩）** 写进 APK 的 `lib/<abi>/`，`zipalign -f -p 4` 对齐
3. `sherpa-onnx.jar` 加入 `javac -classpath`，并作为 `dx` 的第二个输入合并进 `classes.dex`

### 5.8 资源预算（待实测）

| 状态 | 预计增量 |
|---|---|
| **v1 常态（常驻唤醒：服务 + 模型 + 录音线程 + 悬浮球）** | PSS +25~40MB，单核 3~8% 持续（目标；M2 实测，超标则调 chunk/降级点按模式） |
| LISTEN 窗口（6s） | PSS 基本不变，单核约 30~80%（6s 窗口内） |
| 常驻唤醒关闭（仅服务 + 悬浮球待命） | PSS +8~12MB，CPU 0 |
| APK 体积（单 ABI + int8 模型） | 预计 20~40MB（.so 与模型实测后回填） |

---

## 6. 里程碑与验收

| 阶段 | 内容 | 验收 | 依赖设备 |
|---|---|---|---|
| **M0 选型验证（PC）** | 下载运行时与模型、记录体积/MD5；生成 `keywords.txt`（17 条）；用合成/录制 wav 跑全部关键词离线识别，产出命中率表；不达标即换 B1/B2 | Gate 1 通过；产出 `plan-a-ondevice/model_eval.md` | 否（PC） |
| **M1 骨架** | 写 `build.sh`；空 Activity + 加载 `.so` + 加载模型 + 打印版本；查设备 ABI | 设备上 `System.loadLibrary` 成功、模型加载耗时与 PSS 有记录 | 是 |
| **M2 聆听链路** | 悬浮球 + VoiceService + AudioRecord + KWS（全部 17 词）+ 状态机（IDLE/LISTEN/CONFIRM）+ 蜂鸣 + 日志页；先不接动作 | ① 唤醒词 + 16 命令各说 3 次：唤醒率与命令命中率 ≥90%；② **常驻 10 分钟空载**：单核 CPU、PSS、误唤醒次数（目标 0 次/10min，单核 ≤8%）；③ 媒体播放时录音可用；④ 记录命中延迟 | 是 |
| **M3 执行层** | CommandExecutor 16 条命令 + 关机确认 + 权限引导 | 每条指令实测通过（含 3 个 app 启动）；关机确认/超时/取消正确 | 是 |
| **M4 体验与稳定** | 开机自启、前台通知、AudioRecord 异常重开、服务异常拉起、悬浮球状态、界面收尾 | 杀进程/重启后自恢复；连续使用无 ANR/崩溃；息屏/亮屏后唤醒仍可用 | 是 |
| **M5 定版** | 性能报告（空载 CPU/PSS、命中率、延迟）、阈值定档、APK 归档 | 报告 + 定版 APK | 是 |

## 7. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| KWS 自定义关键词命中率低 / 误触发高（尤其「龙猫龙猫」这类叠词） | 核心功能不可用 | M0 先验证；阈值/打分调参；降级到 B1/B2；精简词表；唤醒词备选「你好龙猫」「小度小度」式叠词或其他四字词 |
| **常驻录音 + 常驻识别在 A35 上 CPU 偏高 / 发热** | 整机变慢、耗电 | M2 空载 10 分钟实测；超标则加大音频块、降低算力（单线程/更小 hop）、或默认关常驻改点按模式 |
| ABI 未知 | 打错 .so 直接 `UnsatisfiedLinkError` | M1 第一步读 `ro.product.cpu.abi` 后定 |
| 1GB 内存被系统杀掉 / 与既有常驻工程争内存 | 服务不响应 | 常驻部分只保留单份模型；前台服务 + START_STICKY + 崩溃自愈；PSS 目标 ≤40MB |
| 远场噪声、回声（原厂远场前处理已拆） | 2m 外基本识别不了 | 明确按 1m 内近场；能量 VAD；必要时提示靠近设备 |
| 音源被其他 App 占用（播放视频/音乐时唤醒失效） | 录音初始化失败或数据异常 | 实测播放中唤醒；`AudioRecord` 失败重试 + 选源回退（VOICE_RECOGNITION → MIC） |
| 电视声/音乐声里出现「龙猫龙猫」或命令词 | 误动作 | 命令词双层门控（IDLE 丢弃）；阈值调高；关机两步确认；M2 记录误触发次数 |
| 关机误触发 | 设备突然关机 | 两步确认 + 6s 超时 + 确认态只认「确认关机」 |
| 亮度写入不生效 | 指令看似成功但无变化 | 先写 `SCREEN_BRIGHTNESS_MODE=MANUAL`，写后读回校验 |
| JNI 崩溃 | 整个服务挂掉 | 识别放在独立 Watchdog 保护的线程；崩溃后服务自动重启；其他常驻应用不受影响 |

## 8. 已确认决策（2026-12-29）

1. 触发方式：**v1 同时做**——「龙猫龙猫」常驻唤醒（主）+ 点悬浮球直说（兜底/降级），常驻开关默认开。
2. 打开应用：音乐 → Dsub2000（`github.paroj.dsub2000`）、投屏 → 映湾（`com.weenas.castbay`）、番茄时钟 → Tomato（`org.nsh07.pomodoro`）；另保留系统设置与回桌面。
3. 仍需设备确认（连上后第一步）：`ro.product.cpu.abi`、麦克风/录音通路、播放中录音表现。
