# 原厂语音助手（腾讯 TVS + 思必驰前端）工程逻辑分析与借鉴点

> 分析时间：2026-12-30。原厂 TVS 两个包已从 `/system` 删除（备份：`nr_backup/tvs_removed_20261215/tvs_apps_backup.tar`；工作副本：`nr_audit/tvs/TVSFramework.apk`、`nr_audit/tvs/classes_*.dex`、`nr_audit/tvs2/TVSSystemUI.apk`）。本次全部为离线/只读分析，未改动设备音量、屏幕或任何状态。

## 1. 校正后的真实链路

用户理解的主干是对的，但「AIVP」不是 MTK 平台层，而是**思必驰打包进 TVSFramework 的应用层前端库**（源码路径 `aivp_src/...`，库名 `libAISpeechFrontend.so` / `libAISpeechFrontendTd.so`）。完整链路：

```
ES7210 外置 ADC（mixer_paths: AIN Mux=EXT ADC, builtin-mic: Left/Right PGA Mux=CH0）
  → ALSA/tinyalsa 采集（libMicArrayRecord.so：NativeRecord JNI；内含 alsa_set_pgagain/alsa_get_pgagain 直接设 PGA 增益）
  → 思必驰 AISpeech 前端（libAISpeechFrontend.so，ai_vp_* 流水线，配置在 /system/etc/aifile/AISpeech）
       pre → echo/echo2(AEC) → beamform/bf915Asr + bf915Kws（ASR 与 KWS 双波束）/MVDR/SD
           → ns(降噪) → dereverb/wpe(去混响) → agc/tdagc → DNN VAD + 能量 VAD + dirVAD/DOA
           → ai_kws_native_api（唤醒：一级模型 810KB + 二级模型 770KB）
           → postfiltering/OSD
  → 腾讯 TAS 封装（FeJni / AISpeechFrontendImplDefault / AISpeechFrontEndService）
       输出多路：outputData(ASR)、kwsData(KWS)、nsOutData(降噪)、rawOutData(原始)、outputData2
       + FeProcessParam{azimuth, bestCh, hasKeyWord, vmodelScore, nVolume, nVolume2, ...}
       + VAD 事件流 + 前端诊断码
  → TVSFramework 的 FEApi（统一前端 API：VAD 事件 + WakeupRsp + 唤醒前缓存 mWakeupRecoData + oneshot）
  → TVS 协议（SpeechRecognizer 能力，Opus 编码：com.tencent.kael.codec.audio.opus.OpusManager）
  → 腾讯 TVS / 云小微（ASR → NLU → 技能调度 → TTS）
  → 下行 Opus 解码播放（ExoPlayer / TVSAudioRecorder / AudioTrack），播放参考回送前端做 AEC
  → 全双工/连续对话（ExpectDuplex / ExpectSpeech / FullduplexManager）
  → 对话状态机与 UI（AvatarStateMachine + Listening/Loading/Thinking/Speaking 状态 + lottie）
```

另有两条**备用/兜底引擎**（同在 TVSFramework 内，或系统层）：

| 组件 | 位置 | 说明 |
|---|---|---|
| `libtwakeup.so` / `libtvad.so` | TVSFramework APK `lib/armeabi` | 腾讯自研 Kaldi 风格唤醒（`TEmbeddedWakeup`、`wakeup-pass1-decoder`、`WakeupModel/WakeupPhrase` XML）与 VAD（`TEmbeddedVad`），与思必驰 KWS 并存 |
| `libvoicerecognition.so` / `libvoicerecognition_jni.so` | `/system/lib` | MTK `VoiceWakeup`/`VoiceCmdRecognition`（`setVoiceWakeUpMode`、`wakeupTraining*`），系统层备用 |
| `com.tencent.ai.tvs.offline.commandkws.AudioCommandKWSNative` | TVSFramework | 离线命令词 KWS：`setCommandKws(CommandKwsInfo)`、`setCommandType` |
| `com.tencent.ai.tvs.offline.reco.AudioOfflineRecoNative` | TVSFramework | 离线语义识别：`semanticRecognize`、`semanticUploadGrammar`（云端下发语法）、`startReco/stopReco` |

> 设备为单麦（`ro.mtk_dual_mic_support=0`），`mic_array.cfg` 里的 `INPUT_MIC_COUNT=8` 是通用模板；波束在单麦下退化为单通道增强，但 AEC/降噪/AGC/唤醒仍有效。

## 2. 前端配置（`/system/etc/aifile/AISpeech/FE/model/`）

### `aispeech_frontend.json`

| 键 | 值 | 含义 |
|---|---|---|
| `kws_model_1` / `kws_model_2` | 一级 `dingdangdingdang_20190109_256_batch4`（810 KB）+ 二级 `dingdangdingdang_2nd_fbank_ctx5_20190228`（770 KB） | **两级唤醒**：一级粗筛 + 二级精判 |
| `kws_nospk_thr1/2` | 0.24 / 0.43 | 无人声场景两级阈值 |
| `kws_withspk_thr1/2` | 0.24 / 0.43 | 有人声场景阈值 |
| `kws_nightmode_thr1/2` | 0.24 / **0.9** | 夜间模式二级阈值大幅提高（防误触） |
| `vad_monitor_time` | 4 | VAD 监控时长 |
| `oneshot_time` | 0.5 s | 唤醒后 0.5 s 内开口 → 唤醒词+命令连说（oneshot） |
| `silent_timeout` | 5.0 s | 唤醒后未开口的静默超时 |
| `speech_timeout` | 18.0 s | 单次说话总时长上限 |
| `kws_cache_time` | 1.0 s | **唤醒前音频预缓存**，供 oneshot 回溯截取命令 |
| `mig_kws_thr` | 0.667 | 迁移/二次确认阈值 |

### `aiKwsFrontend.json`

- `digitalGainInDbForKws = 6.0`：**唤醒通道单独加 6 dB 数字增益**（与 ASR 通道分开）。

### `aiSpeechBackend.json`（VAD/后处理）

- `fs=16000`，`frame_shift_ms=16`，`frame_length_ms=48`，`nFrameFeaDim=40`（40 维 fbank），`nFrameInClip=12`
- VAD 模型：2 层 × 200 隐层，`outputsize=2`，`vadMode=3`，`threshold=0.45`
- 能量门限：`speechEnThr=-60`，`speechDiffEnThr=-65`，`dropEndThr=-9`
- 平滑：`smTime_noise=50`、`smTime_top=0.3`、`smTime_fast=0.01`、`smTime_slow=0.3`
- **前后向判别**：`enableFrontBackDisc=true`，`frontProbThr=0.95`，`fbEnDiffThrMax=-12`，`fbEnDiffThrMin=-20`

### 前端库能力（`libAISpeechFrontend.so` 导出符号）

`ai_vp_pre / echo / echo2（AEC）/ beamform / bf915Asr / bf915Kws / bfKws / MVDR / SD / ns / dereverb / wpe / agc / tdagc / vad / DnnVad(mlp_score) / dirVAD / doa3 / doa915 / doa_kws / postfiltering / OSD / ai_kws_native_api`；`AGC 1.7.0`；`BF915KWS_FIXED_OPT_W`、`Azm4KWS`（按方位角的 KWS 波束）。

### 前端诊断码（`FeJni`）

`AI_VP_SYS_INPUT_NORMAL`、`AI_VP_SYS_MIC_CHANNEL_LOST`、`AI_VP_SYS_MIC_LV_MISMATCH`、`AI_VP_SYS_REF_ALL_MUTE`、`AI_VP_SYS_REF_CHANNEL_LOST`。

### 前端 VAD 事件（`FeJni` / `FEApi`）

`audioStart / audioSpeaking / audioPause / audioEnd / audioSilent / audioSilentTimeout / audioSpeechTimeout`，配 `silentCnt / silentTimeoutCnt / forceSilentCnt / frmCnt`；`FEApi` 侧常量 `VAD_SPEAK_START_FLAG / SPEAKING / PAUSE / END / SILENT_TIMEOUT / SPEECH_TIMEOUT`。

## 3. 会话与协议层（TVSFramework）

| 类/机制 | 作用 | 关键字段/方法 |
|---|---|---|
| `FEApi` | 前端统一入口：`onInput(byte[] mic, byte[] ref)`（**mic + 播放参考两路**）、`startRecognition`、`setScence`、`setKwsMode`、`onRecognition`、`mOnshotMode`、`mWakeupRecoData`（唤醒前缓存）、`mWakeupRsp` | `IAIFrontendListener` 回调 VAD/唤醒事件 |
| `WakeupRsp` | 唤醒结果：`sWord`（唤醒词）、`mAngle`（方位角）、`mBeginTime/mEndTime`（采样索引）、`mData` | 与协议 `WakeWordIndices` 对应 |
| `AISpeechFrontendImplDefault` | 前端控制器：`cmdStart/cmdConfig/cmdStop/cmdData`；`feedbackData / feedbackKeyword / feedbackMaybeKeyWord`（**疑似唤醒分级上报**）、`feedbackVoipData`；`VolumeChangeObserver` + `onVolumeChanged` → `FeJni.setVolumeLevel(volumePercent)`（**播放音量联动 AEC 参考**） | `MIC_CMD_START/CONFIG/STOP/CANCEL`、`MIC_FEEDBACK_*` |
| `AISpeechFrontEndService` / `AISpeechSpeakerboxDDClient` | 前端服务化（跨进程 Binder：`ro.tencent.voice.action=com.tencent.dingdang.screenspeaker.BINDER_POOL_SERVICE`） | 主包 `com.tencent.dingdang.screenspeaker`（已随原厂一起移除） |
| `AudioRecordManager` / `TVSAudioRecorder` | 录音（`SAMPLE_RATE_IN_HZ`、`RECORD_BUFFER_SIZE`、`RECOGNIZE_PERIOD`、`createWaveFileHeader`） | 独立 HandlerThread |
| `TVSWakeupReplyManager` | **唤醒应答音随机化**：读取 `/system/etc/wakeuptips/wakeup_tips_config.xml`（scene `default` / `child`；group `top 50% / high 30% / middle 20%`；`sequence="1,2,1,1,2,1,1,8"` 控制节奏）；`Random` 选取后 `AudioTrack` 播放 | 28 个 16k/16bit/1.4 s 短应答音（`2.pcm` 等 + `child_*`） |
| `SpeechRecognizer` 协议 | `StartRecognizeMessageBody{interrupt}`、`RecognizerStartedMessageBody{format, initiator(WAKEWORD/TAP/PRESS_AND_HOLD), language, resultType, semantic, strategy, continuation{dialogRequestId, token}, duplex, WakeWordIndices{startIndexInSamples, endIndexInSamples}}` | 支持服务端 `ExpectSpeech`（继续听）、`StopCapture`、`ExpectDuplexPayload`（全双工） |
| `OpusManager` / `com.tencent.kael` | 上传音频 Opus 编解码（JNI `onEncoderInit/onEncoder/onDecoder`） | 替代裸 PCM 上传（省带宽） |
| `AvatarStateMachine` | 对话状态机：状态 `IDLE / PRE_QUIT / SILENCE_PROMPT / TTS`；消息 `WAKEUP / SPEECH_START / SPEECH_END / TTS_START / TTS_END / SILENCE_TIMEOUT_PROMPT / SILENCE_TIMEOUT_QUIT / DELAY_QUIT / ANIM_END / USER_INTERACT` | 另有 `ListeningState / LoadingState / ThinkingState / SpeakingState / NotRespondingState / ExceptionState` 与各自 lottie 动画 |
| `FullduplexManager` / `FullDuplexConfigUtils` | 全双工（连续对话、免重复唤醒）：`onRecognizationStart/Finished`、`onVolume`、`onSpeechStart/End`、`ExpectSpeech`、`DELAY_EXIT_FULLDUPLEX_TIME`、`NoInputTimer` | 浮层 `FullDuplexFloatViews`、`record_bar_idle2listen/idle_blink/listen/loading` |
| `AudioOfflineRecoNative` / `AudioCommandKWSNative` | 离线兜底：云端下发语法（`semanticUploadGrammar`）→ 端侧离线语义识别；离线命令词 KWS | 断网仍可执行本地命令 |

## 4. 值得借鉴的点（按 A/B 方案映射）

### 4.1 对 A 方案（端侧离线 v2.4）

| 借鉴点 | 原厂做法 | A 现状 | 建议 |
|---|---|---|---|
| **唤醒通道单独增益** | `digitalGainInDbForKws=6.0` | 全链路统一 peakAgc | KWS 前单独加 3–6 dB 数字增益（或降低 wake 阈值），提升远场召回，ASR 不受影响 |
| **夜间/嘈杂模式阈值** | `kws_nightmode_thr2=0.9`（日间 0.43）+ 日/夜模型切换 | 单阈值 `wake 4.0/0.03` | 增加「夜间模式」或「连续误唤醒自动提阈值」：夜间二级确认或阈值 ×2，减少静夜误触 |
| **疑似唤醒预反馈** | `feedbackMaybeKeyWord` 先于 `feedbackKeyword` | 命中即播完整 wake 音 | KWS 分数接近阈值时先只做悬浮球微亮/预开麦，确认后再播 wake 音，减少半截误唤醒的打扰 |
| **oneshot 唤醒词+命令连说** | `oneshot_time=0.5` + `kws_cache_time=1.0` 预缓存 | 唤醒后进入 LISTEN 才开始收命令 | KWS 命中前保留 1 s 环形缓冲；唤醒后 0.5 s 内开口可回溯截取，把「龙猫龙猫 打开设置」一句完成 |
| **沉默提示 vs 直接失败** | `SILENCE_PROMPT` 状态（先提示再退出） | 窗口超时直接播 err 音 | 超时前先播极轻「还在吗」提示（或只闪环），再超时才 err；体验更柔和 |
| **前端健康自检** | `MIC_CHANNEL_LOST / MIC_LV_MISMATCH / REF_ALL_MUTE` | 无 | 主界面/日志加「麦克风无信号 / 持续削波 / 增益异常」诊断（RMS 长期≈0 或峰值贴顶） |
| **播放时 KWS 联动** | `VolumeChangeObserver` + `setVolumeLevel` 回送 AEC 参考 | 提示音播放期间 KWS 仍全速运行 | 播提示音/ok 音期间临时屏蔽 KWS 输入或降灵敏度，避免自触发 |
| **唤醒应答音随机化** | 28 个短应答音，top/high/middle 概率分组 + `sequence` 防连续重复 + 儿童组 | 固定 wake 音（Kenney 上行） | 生成 3–5 个同风格短应答音，随机且不连续重复（可复用现有 `gen_sfx.py`） |
| **显式状态机** | `AvatarStateMachine`（IDLE/PRE_QUIT/SILENCE_PROMPT/TTS + 明确消息） | `VoiceService` 枚举 + 散落超时 | 把状态迁移收敛为显式表（事件 → 状态 → 音效/闪环/超时），便于测试 |
| **显式 VAD 事件** | FE 输出 start/speaking/pause/end/silent_timeout/speech_timeout | 能量阈值 + `sSpeechAt` | 保留现有实现，但把「未开口超时(5s)」与「说话总超时(18s)」分开计数（A 现为 8s/16s 两档，接近） |

### 4.2 对 B 方案（NAS 服务端 + 端侧 B App）

| 借鉴点 | 原厂做法 | B 现状 | 建议 |
|---|---|---|---|
| **`WakeWordIndices`** | `RecognizerStarted` 带唤醒词起止采样索引 | 协议无 | `wake` 帧带唤醒词在流中的起止样本索引（或端侧 `wake_offset_ms`），服务端可据此裁掉唤醒词段、支持 oneshot |
| **`initiator` / `interrupt`** | 区分唤醒词 / 点击 / 长按；`interrupt` 打断播报 | 无 | `wake` 增 `src`（kws/tap），`start` 增 `interrupt` 语义，便于日志与策略 |
| **服务端 `ExpectSpeech` + `continuation`** | 云端要求继续听（多轮），带 token 关联上一轮 | 仅 `confirm` 窗口 | 多轮场景可加 `continue{token, timeout_ms}` 帧，端侧免重新唤醒进入下一轮 |
| **疑似唤醒/预反馈** | maybeKeyWord → keyword 两级回调 | `partial{sp}` 开口信号 | 已有 `sp/ep/final` 三段，可再加 `partial{wake:true}` 预反馈（端侧白闪） |
| **离线兜底** | `semanticUploadGrammar` 云端下发语法 + 离线识别 / 离线命令词 | 无（NAS 断开即不可用） | 端侧保留 6–10 条本地命令词（与 A 类似），NAS 不可达时兜底；或由服务端下发紧凑词表 |
| **前端诊断上报** | `AI_VP_SYS_*` 诊断码 | 无 | `hello`/`ping` 带麦克风电平/峰值/丢帧计数，管理页可见 |
| **唤醒应答音随机化** | 同 A | B 端侧未开始 | B App 直接复用 A 的随机应答音设计 |
| **状态机可视化** | `ListeningState / LoadingState / ThinkingState / SpeakingState` | 协议已有三段反馈 | B App 悬浮球按 `sp / ep / final` 三态 + loading 态设计（与 A 一致风格） |
| **Opus 上传（可选）** | Opus 编码上传 | 裸 PCM 16k s16le（40 ms/帧，~32 KB/s） | 2.4G Wi-Fi 下 PCM 够用；若将来多设备/弱网可加 `format:"opus"` 协商（协议预留字段） |

### 4.3 不建议照搬

- **`android.uid.system` + persistent 常驻**：原厂 TVS 永久持有 `LockCpu` / `ScreenManager` 唤醒锁，导致设备无法自动息屏（已在本项目审计中确认并移除）；A/B 均保持普通应用 + 前台服务。
- **8 麦阵列 / 波束成形 / WPE**：设备单麦（`ro.mtk_dual_mic_support=0`），`mic_array.cfg` 只是模板；A 用 peakAgc + sherpa KWS 已够，B 服务端用 zipformer + SenseVoice。
- **双唤醒引擎并存**（思必驰 KWS + 腾讯 `libtwakeup` + MTK `libvoicerecognition`）：资源浪费（TVS 两进程 RSS 合计 ~200 MB），A 只保留 sherpa 一套。
- **云端技能/LLM/TTS**：用户已明确不做知识问答 LLM、不做 TTS。
- **跨进程 Binder 前端服务**：A 单进程内线程即可；B 端侧也是单进程。

## 5. 证据索引

| 内容 | 路径 |
|---|---|
| TVSFramework APK（含 `libAISpeechFrontend.so`、`libtwakeup.so` 等 25 个 so） | `nr_audit/tvs/TVSFramework.apk` |
| TVS 提取的 dex（classes_0/1） | `nr_audit/tvs/classes_0.dex`、`classes_1.dex` |
| TVSFramework/TVSSystemUI Manifest 文本 | `nr_audit/tvs2/fw_manifest.txt`、`ui_manifest.txt` |
| 原厂前端配置（设备只读读取） | `/system/etc/aifile/AISpeech/FE/model/*.json`、`*.conf`、`mic_array.cfg` |
| 唤醒应答音配置与 PCM（设备只读） | `/system/etc/wakeuptips/wakeup_tips_config.xml`、28 个 `*.pcm`（16k/16bit，~1.4 s） |
| 音频路由 | `/vendor/etc/mixer_paths.xml`（`AIN Mux=EXT ADC`、`builtin-mic: Left/Right PGA Mux=CH0`） |
| MTK 语音音频参数 | `/vendor/etc/audio_param/Speech*.xml`（SpeechDMNR / SpeechEchoRef / SpeechGeneral / SpeechMagiClarity 等） |
| TVS 关闭与备份说明 | `nr_audit/TVS关闭与常驻优化_20261215.md` |

## 6. 落地记录（A v2.5 / B b0.4，2026-12-30）

按 §4 的优先级落地第一批（不涉及模型/词表/阈值/音量/可感知状态；真机仅只读日志验证）。逐项对照：

### 6.1 A 方案（v2.5，端侧离线）

| 借鉴点 | 落地状态 | 实现与文件 | 验证 / 经验 |
|---|---|---|---|
| 唤醒通道单独增益 | ✅ | `KwsEngine.KWS_GAIN_DB=3.0`，`feed()` 统一施加并限幅 ±0.99（live 与回溯帧同路径）；日志 `gain=+3.0dB` | 原厂 6 dB 是「KWS 相对 ASR」；A 只有 KWS 一路且前级 peakAgc 已到 -12 dBFS，取 +3 dB（峰值约 -9 dBFS）保守值；真机 `PERF avg=21.2ms/frame util=42%` 与 v2.4 持平。误触变化待真机实测，可改常量回退 |
| oneshot 预缓存 + 唤醒后回溯 | ✅ | `AudioSource`：1 s AGC 后环 `ringA`、`requestReplay(ms)`、`Sink.onReplay`；`VoiceService`：`ONESHOT_REPLAY_MS=500`、`enterListen(wake)` 触发、`handleKeyword(id, raw, replay)` 忽略重放里的重复 wake；`KwsEngine.feed(..., replay)` | **坑 1**：不能一次喂 10 帧——10×21 ms≈210 ms 突发 > AudioRecord 内部缓冲（51.2 KB≈200 ms，8 路交错 256 KB/s）会溢出；改为 `REPLAY_PER_FRAME=2` 分摊 5 帧还完（单帧最多 3 次 decode 63 ms，累计积压 65 ms）。**坑 2**：KWS 命中后 `sp.reset(st)` 丢掉了唤醒词后已喂入的命令开头，回溯重放正是补这段；重放里再次命中的 wake 必须忽略，否则重置 LISTEN 并重播唤醒音 |
| 沉默提示（SILENCE_PROMPT） | ✅ | `VoiceService.LISTEN_PROMPT_MS=4000`：4 s 无开口 → `Beep.prompt()`（Kenney question_002 下行三音，RMS 0.11）+ 琥珀闪环（flash 4）；8 s 到点仍 err | **坑**：唤醒音回响会被电平门限当成「人声」导致提示永不触发 → `WAKE_GUARD_MS=450`（覆盖最长唤醒音 wake2=420 ms），窗口开始 450 ms 内不计 `sSpeechAt`/延窗；oneshot 回溯帧不参与电平统计 |
| 唤醒应答音随机化 | ✅ | `dev_test/gen_sfx.py`：`wake1/2/3` = confirmation_001/002/003（RMS 0.15/0.15/0.13）；`Beep.wake()` 随机且不连续重复；删除旧 `wake.pcm`（保留只有 wake.pcm 时退化单音分支） | 同套 Kenney 音色保持统一；wake3 音区偏高（2.3k–9.4k）故降 RMS 到 0.13；日志 `wake1/wake2/wake3 played` 可核对分布 |
| 播放时屏蔽 KWS | ✅（仅 IDLE） | `Beep.busy()`（播放时长 +150 ms）；`VoiceService` 在 `sState==ST_IDLE && Beep.busy()` 时跳过 `kws.feed` | LISTEN/CONFIRM 不能屏蔽：唤醒音后紧接命令、oneshot 回溯也在 LISTEN 内；IDLE 态 ok/err/heard 播放期间本来就忽略语音命令 |
| 前端健康自检 | ✅（轻量） | `VoiceService.tick` 每 5 s 用 `AudioSource.recentStats(3)`（AGC 前）判 `mic_silent`（RMS < -85 dB）/ `mic_clip`（峰值 > -1 dB），变化才记 `MIC: diag=...`；`sMicDiag` → 主界面状态行「麦克风 正常/异常」 | 用 AGC 前电平，避免 AGC 把静音抬起来掩盖无声；安静房间实测 `rms=-66.9 peak=-55.2` 判 ok |
| 显式状态机 | ⏸ 未做 | 现有枚举 + tick 超时已可维护；改造收益低于风险 | 记入后续可选 |
| 夜间/嘈杂模式阈值 | ⏸ 未做 | 需用户设定入口（夜间时段/手动开关），且 A 无 KWS 分数输出；若真机 +3 dB 后误触增多，优先降增益/提阈值 | 待真机反馈后再定 |
| 疑似唤醒预反馈（maybeKeyWord） | ⏸ 未做 | sherpa KWS 只在过阈值时给结果、不暴露连续分数；悬浮球白闪已在命中瞬间反馈 | 后续若换 KWS 引擎再考虑 |
| 显式 VAD 事件分档 | 保持现状 | A 已为 8 s 窗口 + 16 s 上限 + 1.2 s 延窗（原厂 silent_timeout 5 s / speech_timeout 18 s），数值接近 | 不改 |

A 侧文档：`plan-a-ondevice/model_eval.md` §18（设计取舍、真机验证、复现/回退）、`README.md` v2.5、`dev_guide.md`、`docs/scheme-a-ondevice.md`。APK `龙猫语音助手-v2.5.apk` 19,779,966 B / MD5 `71a7d6df944e9ded5f7622f50e433c07`，已装机（pid 10903）。

### 6.2 B 方案（b0.4，服务端）

| 借鉴点 | 落地状态 | 实现与文件 | 验证 / 经验 |
|---|---|---|---|
| `WakeWordIndices` → oneshot 裁剪 | ✅ | `wake.ww{start,end}`（16 kHz 采样索引，相对流首样本）；`Session(wake_trim=end-start)` 在 `feed_pcm` 最前按采样丢弃（不进 VAD/流式 ASR/两遍缓存/`audio_ms`，跨 40 ms 帧边界安全），上限 10 s（`MAX_WAKE_TRIM_SAMPLES=160000`）；非法 ww 忽略不报错 | 真实模型：「龙猫龙猫+回桌面」拼接 wav，裁剪后 `final.text=回桌面。` `exact 1.0`（ep→final 234 ms）；不裁剪时 `龙猫龙猫回桌面。` 仅 `contains 0.429`。裁剪必须在 ASR 之前做（不能靠 NLU 去掉唤醒词，否则 score/match 降级） |
| `initiator` / `interrupt` | ✅（日志级） | `wake.src` 允许 `kws`/`tap`/`key`；`wake.interrupt` bool；写入 `session_start{src, interrupt, ww, trim_samples}` | 仅日志/策略用，不改变识别行为（旧端不传默认 `kws`/`false`） |
| 疑似唤醒预反馈 | ✅ | 收到合法 `wake` 立即 `partial{sid, wake:true}`（无 `text`）并 `drain` | 真实服务端 33 ms 到端；注意旧端解析 `partial` 要按可选字段处理（不能硬取 `text`），测试断言同步更新 |
| 前端诊断上报 | ✅ | `hello`/`ping` 可选 `diag`；`_sanitize_diag` 白名单 6 键（`mic_rms_db, mic_peak_db, dropped, clips, kws_avg_ms, kws_util_pct`），存 `dev_meta.diag/diag_ts`；`/api/overview` 下发；管理页设备行渲染 | 白名单过滤防任意 JSON 灌入管理页；ping 更新 diag 不产生额外日志（避免每 2 s 刷屏） |
| 服务端 `ExpectSpeech` + `continuation` | ⏸ 未做 | 多轮场景需要端侧 B App 配合（免重新唤醒进入下一轮），协议预留 `continue{token,timeout_ms}` 待 B App 开工时再加 | 单轮命令为主，暂不加帧类型 |
| 离线兜底（云端下发语法） | ⏸ 未做（P3） | B App 未开工；方案里已定 P3 本地 6 条兜底词表 | 待 B App |
| 唤醒应答音随机化 / 状态机可视化 | 已在 A 落地 | B App 直接复用 A v2.5 设计（见 `plan-b-nas/client/README.md`） | — |
| Opus 上传（可选） | ⏸ 未做 | 2.4G Wi-Fi 下 32 KB/s PCM 够用；协议 `format` 预留 | 待弱网/多设备实测后再定 |

B 侧文档：`plan-b-nas/protocol/protocol-v1.md` §3.2 / §5.3 / §5.4 / §8、`plan-b-nas/server/BENCH.md` §6、`plan-b-nas/server/README.md`、`plan-b-nas/README.md`、`plan-b-nas/client/README.md`、`docs/scheme-b-nas.md`。测试 **60 项全过**（新增 4 项），`net_stability.py` 6/6。

### 6.3 经验小结

1. **原厂参数是相对量，不是绝对值**：`digitalGainInDbForKws=6.0` 是 KWS 相对 ASR 的差；只有 KWS 一路时不能照抄，要结合前级 AGC 目标电平重新取保守值并留回退开关。
2. **回溯/预缓存的瓶颈往往在采集缓冲**：音频线程上任何「补喂历史帧」都会让录音缓冲积压，必须按帧分摊（A 用每帧 2 帧、5 帧还完），并在日志里确认无 `buffer overflow`。
3. **提示音与语音检测互相干扰**：任何提示音播放窗口都要在「人声判定」里加保护窗（A 的 `WAKE_GUARD_MS=450`），否则沉默提示/人声脉冲会被自己的提示音回响触发。
4. **唤醒词必须在上游裁掉**：B 的 oneshot 若让唤醒词进入 ASR，NLU 只能靠 `contains` 兜底（score 0.43），裁剪后才是干净的 `exact 1.0`；裁剪按采样在 `feed_pcm` 最前做，天然跨帧安全。
5. **新增下行帧字段要同步旧端断言**：`partial{wake:true}` 没有 `text`，端侧/测试都要按可选字段解析；协议文档 §8 明确写出这一点。
6. **不改可感知状态是硬约束**：A v2.5 的真机验证只做了安装 + 拉起 + 只读日志（`PERF`/`MIC`/`BEEP`/`KWS` 行），唤醒音、oneshot、沉默提示、+3 dB 的实际体感留给用户人声实测。
