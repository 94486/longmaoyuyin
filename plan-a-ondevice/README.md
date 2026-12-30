# 龙猫语音助手（com.local.dingvoice）v2.8

> **方案 A（端侧全离线）详细文档**，位于 `plan-a-ondevice/`。两套并行方案的总览见仓库根 `README.md`，方案 A 的定位与边界见 `docs/scheme-a-ondevice.md`；方案 B（NAS 识别）见 `docs/scheme-b-nas.md`。

Android 8.1 离线语音控制（叮当 / MT8167 / 1GB RAM / root）：
常驻唤醒词 **龙猫龙猫**（或点悬浮球）→ 屏幕熄灭时自动亮屏 + 上行提示音，8 秒内说指令（检测到说话会自动延长，最长 16 秒）。
v1.3 重点：**61 种说法（17 类指令）** + 逐词阈值/加权 + 8 路束搜索 + 2 线程解码，唤醒与命令词召回明显提升。
v1.4 重点：**提示音改为 Kenney Interface Sounds（CC0）**，播放走**媒体流、完全跟随系统媒体音量**（不再占用/改写闹钟音量），整体响度下调约 3.5 dB。
v1.5 重点：**远场拾音前级**——送给 KWS 的音频加「峰值包络 AGC（-15 dBFS 目标，最大 +22 dB，2 s 释放）+ 限幅」，唤醒/命令窗口的语音活动门限改为跟随底噪自适应。离线 5 dB 噪声下远场小声（-24 dB）召回 **86.8% → 95.1%**。
v1.6 重点：**收紧误触发**——删除 8 个在日常对话中会被子串误命中的独立短词（继续 / 静音 / 设置 / 投屏 / 番茄 / 锁屏 / 确认 / 确定），词表 61→53 种说法；IDLE 下被忽略的命中会落盘 3 s 原始音频供诊断（`files/false_hits/`）。
v1.7 重点：**唤醒亮屏**——说「龙猫龙猫」唤醒成功时，若屏幕处于熄灭状态则自动点亮屏幕（已亮则不做任何事），不再需要用手去按电源键。
v1.8 重点：**唤醒词专项调优**——「龙猫龙猫」关键词权重 2.0 → **4.0**（阈值 0.08、束宽 8 不变）；在 8 音色（含 2 个方言）× 5 语速 + 音高的 48 条新语料、5 种声学条件下，唤醒总召回 **196/240 → 212/240**（干净 48/48、10 dB 噪声 47/48、5 dB 44/48、混响+噪声 47/48）；单「龙猫」的 16 句负样本无误唤醒，实录环境噪声 0 误触。
v1.9 重点：**语速 / 停顿 / 口音鲁棒性**——新增 11 个普通话音色（含 3 个台湾腔）× 7 档语速（-60%~+90%）、逗号停顿、0.15~0.80 s 间隔语料共 649 条；唤醒词阈值 0.08 → **0.03**、束宽 8 → **10**（权重 4.0 不变）。新语料唤醒总召回 **467 → 516/649**（10 dB 噪声 61→74/77、5 dB 58→66、混响 54→64、干净 75→76/77），旧唤醒集 212→215/240、命令词回归持平略升；误触代价为 hard_neg 13→15、neg_short 19→21（均为 LISTEN 窗口内命令词子串，唤醒误触/单「龙猫」/实录环境仍为 0）。
v2.0 重点：**更名「龙猫语音助手」+ 自绘启动图标**（`res/mipmap-*/ic_launcher.png`）；包名/签名/数据保持不变，升级为覆盖安装。并补充「权限边界（非 root / root）」与「通用命令层」设计，见下文两节。
v2.1 重点：**图标品牌化重设计**（方案 9 选 1）：深夜蓝渐变底 + 白色方圆形龙猫（圆耳、无腮红胡须、耳/脸分层投影）+ 暖珊瑚强调色 + 三圈声波涟漪 + 轮廓辉光，48 px 仍清晰；仅换图标与版本号，语音逻辑同 v1.9/v2.0。
v2.2 重点：**图标回归「取形」**——去掉眼/鼻/嘴/耳内色等具象五官，只保留龙猫的识别轮廓（两只圆立耳 + 宽脸超椭圆剪影，纯白→冰蓝渐变 + 轮廓辉光），脸中负形挖出三条声波竖条作为「语音」记号，耳与脸之间用负形割缝分层；深蓝青底与细涟漪不变，48 px 仍清晰；仅换图标与版本号，语音逻辑同 v1.9。
v2.3 重点：**基础能力框架 + 首次安装引导 + 远场前级优化**——① `assets/commands.json` 注册表（16 条命令 / 53 说法，说法与动作同源）驱动词表生成与执行，`CommandExecutor` 改为动作 DSL 解释器；② 能力分级与安装引导卡（录音/悬浮窗/写设置/白名单 4 项基础 + 设备管理器/Root 2 项完整能力，Root 按钮主动申请；无 root 时息屏降级 `lockNow()`）；③ 新增导出广播入口 `CmdReceiver`（token 鉴权，`risk≠safe` 需 `--ez confirm true`）；④ 远场前级 AGC 改 `-12 dBFS / +32 dB / 4 s`：低电平远场 5 dB SNR 召回 50→64/77、0 dB 27→39/77，近场带噪持平，8 分钟×3 实录噪声 0 误触；⑤ 新增 `dev_guide.md`（二次开发与移植指南）。
v2.4 重点：**语音控制体验：反馈 + 延时**——① **即时/结果分层反馈**：命令执行移出主线程（`executeAsync`），命中瞬间悬浮球白闪「已收到」，执行超过 ~70 ms 补播极轻「heard」短点音（Kenney select_001，-10 dB），完成后再播 ok/err 并闪绿/红环；LISTEN 中检测到人声时悬浮球内圈白环脉冲（450 ms 淡出）；聆听窗口/确认窗口超时也补失败音；主线程 tick 150→100 ms。② **延时**：KWS 喂帧 100 ms→**50 ms**（平均少等半帧 ≈25 ms；并修复 JNI `acceptWaveform` 按数组全长取样本的喂帧长度 bug，见 `model_eval.md` §17），真机 `PERF avg=21.4ms/frame util=43%` 与 v2.3 总 CPU 持平；③ 命令执行耗时落日志 `CMD: exec <id> ok <N>ms`；④ 新音效 `assets/sfx/heard.pcm`（62 ms，×0.55）。
v2.5 重点：**落地原厂 TVS/思必驰前端的 6 项可借鉴经验**（详见 `docs/original-voice-analysis.md` §6、`model_eval.md` §18）——① **KWS 通道独立增益 +3 dB**（原厂 `digitalGainInDbForKws=6.0` 只加唤醒通道；A 全链路仅 KWS 一路且前级 AGC 已到 -12 dBFS，保守 +3 dB，`KwsEngine.feed` 统一施加并限幅）；② **oneshot 预缓存**：AudioSource 另存最近 1 s AGC 后样本，唤醒命中后回溯 500 ms 重放给 KWS（每帧最多补喂 2 帧，5 帧内还完，录音缓冲不溢出），「龙猫龙猫 + 命令」一口气说完时把唤醒词后被 reset 丢掉的命令开头补回来（重放里重复命中的 wake 自动忽略）；③ **沉默提示**：LISTEN 4 s 未开口先播很轻的下行提示音 `prompt`（Kenney question_002）+ 琥珀闪环，8 s 超时仍走 err（对应原厂 `SILENCE_PROMPT`）；④ **唤醒应答音随机化**：`wake1/wake2/wake3`（confirmation_001/002/003）随机且不连续重复（对应原厂 28 条应答音随机）；⑤ **IDLE 态提示音播放期间屏蔽 KWS**（`Beep.busy()`，避免 ok/err 自触发；LISTEN/CONFIRM 不屏蔽）；⑥ **前端健康自检**：每 5 s 看最近 3 s（AGC 前）RMS/峰值，`mic_silent`（RMS < -85 dB）/ `mic_clip`（峰值 > -1 dB）变化才记日志，主界面状态行显示「麦克风 正常/异常」（对应原厂 `MIC_CHANNEL_LOST` 等诊断码）。另：唤醒音窗口 450 ms 内不把人声回响计入「正在听」脉冲（`WAKE_GUARD_MS`）。
v2.6 重点：**修复「播放音乐」不打开 Dsub2000（词表前缀冲突）**——原词表里 `play_pause` 的「播放」「开始播放」会在「播放音乐 / 开始播放音乐」开头先命中并 reset 流，后面的「音乐」再也到不了 `open_music`（18:44:44 日志实证 `HIT: play_pause__播放 → CMD play_pause ok`）。改为：`open_music` 增加说法 **「播放音乐」**，`play_pause` 去掉 **「播放」「开始播放」**（保留 暂停 / 暂停播放 / 继续播放 / 停一下）；顺带「暂停播放」不再被拆成 暂停+播放 两次命中。真人二测离线（`dev_test/plan_test_v26.md`）：「播放音乐」「现在开始播放音乐」→ `open_music(播放音乐)`，其余 63 个命中不变，1857 首测 11 命中不变；设备 12 段 `false_hits` 实录复验 +4 dB 无召回收益且在最静一段出现「关机」底噪幻觉 → **KWS 增益保持 +3 dB 不改 4 dB**。词表 53→52 种说法。
v2.7 重点：**作者署名**——主界面标题下方新增一行「作者：略懂的大龙猫」（`MainActivity.AUTHOR`）；版本号改为从 APK 清单读取（`verName()`，修掉 v2.6 界面仍显示 v2.5 的漂移）；语音逻辑同 v2.6。
v2.8 重点：**失败提示音改柔和 + 主界面视觉改版**——① 失败/取消/超时音由 Kenney `error_007`（带噪、偏响、听感怪）换成自合成**柔和下行双音 B4(494Hz)→G4(392Hz)**（纯正弦 + 12% 二次谐波，12~14 ms 缓起、指数衰减缓落，无噪；360 ms，RMS 0.115，峰值 0.34；`gen_sfx.py:build_err_soft`，兜底合成音同步改为 494/392）；② 主界面重做视觉（`MainActivity`，逻辑不变）：顶部墨青渐变 Hero（图标 + 标题 + 版本徽标 + 作者 + 实时状态胶囊 + 电平条）、卡片 18dp 圆角带投影、运行状态改为 4+4 指标磁贴 + 「最近命中」横幅、安装引导全部完成后自动收起（点标题可展开）、开关/按钮/命令标签统一胶囊风格、指令表按分类圆点分组且每条命令一枚标签、识别日志改深色终端面板。

- 规划：`PLAN.md`
- 二次开发 / 移植指南：`dev_guide.md`
- 模型与词表评测：`model_eval.md`
- 当前 APK：`app.apk` / `龙猫语音助手-v2.8.apk`，**19,808,672 B**，MD5 `cc84607dfb44264bb469082f2448edb6`，versionCode 19 / versionName 2.8
- 状态：v2.8 已构建并安装（20:59 安装，服务 pid 13271 运行中；日志 `BEEP: sfx loaded: wake[270ms/420ms/300ms] ok=377ms err=360ms arm=270ms heard=62ms prompt=300ms`、`KWS: model loaded ... gain=+3.0dB`、`AUD: open ... deint=8/3`，屏幕保持熄灭、音量未动），**待用户打开主界面看新版视觉、并在「测试提示音」里听新的失败音**

## 构建

```bash
cd plan-a-ondevice && bash build.sh   # 在仓库根执行；也可直接在本目录 bash build.sh
# 产物 app.apk（约 19.7MB：int8 模型 4.82MB + sherpa JNI v7a + onnxruntime 1.17.1 v7a + 提示音 PCM 100KB + 官方字体/代码）
# 注：dev_test/、m0_audio/、model_dl/、out/、*.apk、dv.jks、.venv/ 等本地评测与构建产物不入库（见 .gitignore）
```

工具链默认放 `.tools/`：`.tools/android/android-8.1.0`（aapt/javac/dx/zipalign/apksigner）+ `.tools/jdk-17.0.13`，无 Gradle（可用 `DV_TOOLS` 环境变量覆盖）。
JNI 依赖两个原生库：`libsherpa-onnx-jni.so`（来自 Maven AAR `com.bihe0832.android:lib-sherpa-onnx:6.25.21`）和
`libonnxruntime.so`（来自 `com.microsoft.onnxruntime:onnxruntime-android:1.17.1`，JNI 实际依赖版本 1.17.1），
两者均以 Stored 方式写入 `lib/armeabi-v7a`。

## 安装

```bash
export MSYS_NO_PATHCONV=1
A=adb
"$A" -s SN-DEMO-0001 install -r plan-a-ondevice/app.apk
"$A" -s SN-DEMO-0001 shell "pm grant com.local.dingvoice android.permission.RECORD_AUDIO; appops set com.local.dingvoice SYSTEM_ALERT_WINDOW allow; appops set com.local.dingvoice WRITE_SETTINGS allow"
"$A" -s SN-DEMO-0001 shell "am start -n com.local.dingvoice/.MainActivity"
```

首次启动后 App 会用 root 自动把自身加入系统电量白名单（`dumpsys deviceidle whitelist +com.local.dingvoice`），
避免后台时因 app idle 导致服务被系统停掉；无 root 时可点界面「电池白名单」按钮走系统弹窗。

## 指令表（52 个关键词 → 17 类指令，v2.6）

| 类别 | 说法（任一说中即执行 → 指令 id） |
|---|---|
| 唤醒 | 龙猫龙猫 → 若屏幕熄灭则自动亮屏 + 提示音，开始聆听（`wake`） |
| 关机 | 关机 → 进入确认（`shutdown`）；确认阶段说 **确认关机 / 确定关机** 或**再说一次 关机** 才执行关机（`confirm_shutdown`，8 秒内有效；v1.6 起裸「确认 / 确定」不再生效，避免「确认一下」误关机） |
| 息屏 | 息屏 / 关屏 / 关闭屏幕 / 熄灭屏幕（`screen_off`；v1.6 去掉「锁屏」） |
| 回桌面 | 回桌面 / 返回桌面 / 回到桌面 / 回主界面 / 返回主界面 / 回主页（`home`） |
| 设置 | 打开设置 / 系统设置（`open_settings`；v1.6 去掉裸「设置」） |
| 播放暂停 | 暂停 / 暂停播放 / 继续播放 / 停一下（`play_pause`；v1.6 去掉裸「继续」；v2.6 去掉「播放」「开始播放」以免截断「播放音乐 / 开始播放音乐」） |
| 下一首 | 下一首 / 下一曲 / 下一首歌 / 切歌 / 换一首（`next`） |
| 上一首 | 上一首 / 上一曲 / 上一首歌（`prev`） |
| 音量加 | 音量加 / 大点声 / 音量大一点 / 调大音量 / 声音大一点（`vol_up`） |
| 音量减 | 音量减 / 小点声 / 音量小一点 / 调小音量 / 声音小一点（`vol_down`） |
| 静音 | 静音模式（`mute`；v1.6 去掉裸「静音」） |
| 亮一点 | 亮一点 / 调亮一点 / 屏幕亮一点（`bright_up`，步进 +25，夹在 10..255，回读校验） |
| 暗一点 | 暗一点 / 调暗一点 / 屏幕暗一点（`bright_down`，步进 −25） |
| 音乐 | 打开音乐 / 听音乐 / 播放音乐（`open_music` → `github.paroj.dsub2000`；v2.6 新增「播放音乐」） |
| 投屏 | 打开投屏（`open_cast` → `com.weenas.castbay`；v1.6 去掉裸「投屏」） |
| 番茄时钟 | 番茄时钟 / 番茄钟 / 打开番茄钟（`open_tomato` → `org.nsh07.pomodoro`；v1.6 去掉裸「番茄」） |

### 关键词表与参数（v1.9，源文件 keywords_raw_v19.txt）

- 源文件：`assets/keywords_raw_v19.txt`（原文 + 每词 `:score #threshold @id`；v1.6 在 v13 的 61 词基础上删去 8 个高歧义独立短词；v1.8 把唤醒词权重由 2.0 调到 4.0；v1.9 把唤醒词阈值由 0.08 降到 0.03，其余词条与参数不变）
- 生成：`python m1_gen_keywords.py` → `text2token --tokens-type ppinyin` → 手工修正「调」读音（`tiáo`）+ 给每个 `@phrase` 追加中文别名 → `assets/keywords.txt`（构建时复制到 `assets/model/`）
- 解析：`@wake__龙猫龙猫` 形式，`KwsEngine` 按 `__` 切出 id；**命中日志会显示命中的具体说法**（如 `HIT: play_pause__暂停`），方便排查误触发/串词
- 参数：唤醒 `:4.0 #0.03`（v1.9；v1.8 为 `:4.0 #0.08`）；命令词 `:1.6 #0.14`；全局 `keywords_threshold=0.25 / keywords_score=1.0` 仅作缺省
- 解码：`max_active_paths=10`（v1.9；v1.8 为 8）、`num_threads=2`、`num_trailing_blanks=1`（束宽对多别名词表与快读/慢读召回提升最大，详见 `model_eval.md` §8、§13）

## 提示音（v1.4：Kenney Interface Sounds，CC0，跟随媒体音量）

`Beep.java` 使用 **Kenney Interface Sounds**（https://kenney.nl/assets/interface-sounds ，CC0 1.0，可商用/修改/随包分发，无需署名；许可随包放在 `assets/sfx/LICENSE-Kenney-Interface-Sounds.txt`）。
源 wav 在 `dev_test/kenney/wav/`（GitHub 镜像 `Calinou/kenney-interface-sounds`），脚本离线裁剪 → 去头静音 → 重采样 48k 单声道 16bit → RMS 归一（≈0.15）→ 淡入淡出 → 存为 `assets/sfx/*.pcm`（合计 100KB）。
运行时用 AudioTrack（`USAGE_MEDIA → STREAM_MUSIC`，小 buffer 256ms + 分块写入）低延迟播放，无人声、非 TTS。
生成脚本：`dev_test/gen_sfx.py`（可复现，修改 `SPEC` 即可换音效）。

| 时机 | 源文件 | 音色 / 时长 |
|---|---|---|
| 唤醒成功（语音或点悬浮球） | `confirmation_001.wav` | 柔和上行四音 C4→G4→G5→D6，270 ms |
| 指令执行成功 | `confirmation_004.wav` | 完整上行五音（更长更饱满，与唤醒音区分），377 ms |
| 失败 / 取消 / 确认超时 | 自合成（v2.8，`build_err_soft`） | 柔和下行双音 B4→G4（纯正弦+少量二次谐波、无噪、缓起缓落），360 ms |
| 识别到“关机”待确认 | `question_003.wav` | 上扬询问音（尾音上挑），270 ms |
| 主界面「测试提示音」 | 四段依次播放 | 1.73 s（段间 150 ms 停顿），并 toast 显示当前媒体音量 |

音量策略（v1.4 重做）：
- **完全跟随系统媒体音量**：播放走 `USAGE_MEDIA / STREAM_MUSIC`，代码里不调用 `setStreamVolume`、不抬高、不改写、不还原；
  机身音量键与语音「音量加 / 音量减 / 静音」调的都是媒体音量，提示音随之变大变小，媒体音量为 0 时提示音静音；
- PCM 按 RMS≈0.15 归一（峰值 ≤0.61），播放再乘 `GAIN=0.65`，四连播 demo 再乘 `DEMO_GAIN=0.85`（有效 RMS≈0.097，比 v1.2 的 ~0.144 低约 3.5 dB）；
- 真机实测（`dev_test/rec_v{1,5,9}.wav`，底噪 ≈-66 dB；测量用 GAIN=0.80 / 归一 0.18 的调试版）：demo 峰值 媒体音量 1/15 ≈-55 dB（仅安静环境可闻）、5/15 ≈-37 dB、9/15 ≈-21 dB，随音量明显阶梯变化；
- 最终版（归一 0.15 + GAIN 0.65 + demo×0.85）在此基础再低约 4.8 dB，推算 1/15 ≈-60 dB、5/15 ≈-42 dB、9/15 ≈-26 dB，与旧版闹钟流固定在 11/15 的 -22.8 dB 相比不再突兀；
- 实测「测试提示音」四连播不会被麦克风回采误触发唤醒（demo 期间 0 次 HIT）；如需整体更轻/更响：改 `Beep.GAIN`（0.5~0.8）后 `bash build.sh`。

## 误触发收紧（v1.6）

现象：v1.5 在 IDLE 下出现 3 次 `play_pause__继续` 命中（环境电平约 -65 dB，均被 `ignored(idle)` 丢弃）。排查与结论：

- **提高短词阈值无效**：日常语境负样本 `m0_audio/neg_short`（48 条含短词的非指令句）在短词阈值 0.14 / 0.20 / 0.26 下误触均为 41/48——这是子串匹配本身（句中完整出现「继续」）造成的，不是置信度问题。
- **做法：删 8 个高歧义独立短词**（继续 / 静音 / 设置 / 投屏 / 番茄 / 锁屏 / 确认 / 确定），词表 61→53 种说法，改用带前缀的说法（继续播放、静音模式、打开设置、打开投屏、番茄钟／番茄时钟、息屏／关屏等）；其中删掉裸「确认 / 确定」同时消除了「确认一下时间」在确认窗口里误关机的风险，现在必须说「确认关机 / 确定关机 / 再说一次 关机」。
- **效果**：neg_short 误触 41→19（剩余为保留的核心词子串：播放器→播放、暂停营业→暂停、自动切歌→切歌、关机前→关机、开始播放音乐→开始播放）；hard_neg 17→12；neg_noise10 仍 0；错配 0。代价：alias2 少 84 条（=7 个被删别名的语料，预期内；其余 384 条仍 100%），tts 少 12 条（「静音」语料，改说「静音模式」）。
- **诊断落盘**：IDLE 下被忽略的命令词命中，会记录命中前 3 s 的 AGC 前原始电平（`VC: idle hit peak3s=.. rms3s=..`），并把 3 s WAV 存到 `files/false_hits/f_<时间>_<id>.wav`（最多留 12 段），便于事后确认真实误触来源。

## 远场拾音前级（v1.5）

背景：用户反馈"识别灵敏度不够"。实测排查（详见 `model_eval.md` §9）：麦克风链路正常（6 路麦语音 SNR≈18–20 dB），模型离线召回 99%；问题是**远场/小声时输入电平比模型熟悉的语料低约 24 dB，带噪条件下召回随电平下降**（tts_noise5 在 -24 dB 时 95.1% → 86.8%）。

两项尝试的结论：
- **六路麦平均 / 能量选路：无收益，未采用**。6 路麦高度相关（语音段 r=0.96–0.99，噪声段 r=0.96–0.98；1–2 kHz 语音 0.62 vs 噪声 0.53，4–7 kHz 0.09 vs 0.06），6 路平均后语音 -52.4→-52.5 dB、噪声 -66.4→-66.6 dB，**SNR 仅 +0.1 dB**；相位 4 整体响 0.8 dB 但 SNR 不变。
- **逐块门控软 AGC：反而更差**（noise5@-24 dB：86.8% → 85.3%），增益随音节波动会破坏 KWS 特征。
- **采用：峰值包络 AGC + 限幅**（`AudioSource.preProcess`）：每 10 ms 取块峰值，包络瞬时跟峰、**2 s 释放**；提升量 = clamp(-15 dBFS − 峰值dB, 0, +22 dB)；提升 ≤0.05 dB 的块**原样直通**；提升后限幅 ±0.99。只作用于送 KWS 的样本，`LVL`/`db` 仍是原始电平（显示与延窗判定不受影响）。

离线评测（`dev_test/peakagc_proto.py`，204/224 条 TTS/噪语料，`keywords.txt` paths=8）：

| 条件 | 前级前 | 前级后 |
|---|---|---|
| 远场小声 noise5 @ -24 dB（≈真实用户语音电平：语料 -21 dBFS vs 实录 -45 dBFS） | 86.8% (177/204) | **95.1% (194/204)** |
| 远场 noise10 @ -24 dB | 95.1% | **97.1% (198/204)** |
| 远场干净 clean @ -24 dB | 90.6% | 89.7–90.2%（持平） |
| 近场大声 clean @ 0 dB | 90.2% | 89.7–90.2%（持平，直通） |
| 普通噪语音 noise5 @ 0 dB | 95.1% | 93.1–94.6%（±1–2 条边缘样本波动） |

其它：
- `AUD: open ... pre=peakAgc(-15dB,+22dB)` 会打进日志，方便确认前级生效；`AudioSource` 打开录音时重置包络。
- **窗口延长门限自适应**（`VoiceService`）：原来固定 `db > -48 dB` 才顺延，远场人声（约 -50 dB）不会被延长；v1.5 改为 `db > max(-54, 底噪 + 6 dB)`，底噪在 IDLE 时慢跟踪（下降 ≈1 s，上升 ≈10 s）。安静环境门限约 -54 dB，正态环境噪声（实录 -66 dB）不会误触发延长；有电视等持续噪声时门限自动抬高。

- **v2.3 远场前级再优化（`model_eval.md` §16）**：把语音加到真实远场电平（峰值 -35/-45/-55 dBFS）后发现旧参数 `-15 dBFS/+22 dB/2 s` 的 makeup 不够（-55 dBFS 时只补到 -33 dBFS），且 1 s 释放在近场带噪停顿段会把底噪抬到目标（pumping）。扫参后改为 **`-12 dBFS` 目标 / `+32 dB` 上限 / `4 s` 释放**：低电平远场 5 dB SNR 召回 50→64/77、0 dB SNR 27→39/77，中远场 -45 dBFS 0 dB SNR 37→49/77，近场带噪 70→75/77（raw 76）；3×8 分钟实录噪声 0 误触，负样本命中 37~38/120（旧 38~39）。日志 `pre=peakAgc(-12dB,+32dB,rel4s)`。

## 唤醒词专项优化（v1.8）

问题：原唤醒词语料只有 12 条（4 音色 × 3 语速），缺乏带噪/混响/方言/近音负样本，难以判断「龙猫龙猫」的薄弱点。

新建专项评测集（`m0_wake_gen.py` + `m0_wake_mix.py`，共 240 条）：
- 正样本 48 条：8 个音色（6 个普通话 + 辽宁小北 / 陕西小妮 2 个方言音色）× 5 语速（-30%~+30%），另加 4 音色 ±20Hz 音高；
- 5 种条件：干净（峰值归一 -15 dBFS，对齐运行时 AGC 目标）、10 dB 粉噪、5 dB 粉噪、10 dB 人声背景（TV/旁人说话）、0.35 s 混响 + 10 dB 粉噪；全部经过与 `AudioSource.preProcess` 一致的峰值 AGC；
- 负样本 32 条：16 句含单次「龙猫」的易混句 × 2 音色（如「长毛龙猫需要经常梳毛」「龙猫是一部很好看的动画电影」）。

结论（`m3_wake_eval.py`，paths=8；唤醒样本 48 条/条件）：

| 配置（score/thr） | 干净 | 10 dB 噪声 | 5 dB 噪声 | 人声背景 10 dB | 混响+噪声 | 合计 /240 |
|---|---|---|---|---|---|---|
| 2.0 / 0.08（v1.7 基线） | 47 | 44 | 37 | 24 | 44 | 196 |
| 3.0 / 0.10 | 48 | 47 | 42 | 26 | 46 | 209 |
| 3.5 / 0.10 | 48 | 47 | 42 | 26 | 46 | 209 |
| **4.0 / 0.08（v1.8 采用）** | **48** | **47** | **44** | **26** | **47** | **212** |

调参发现：
- **阈值不是瓶颈**：0.04~0.14 之间结果逐条完全一致（有效命中的平均后验概率远高于 0.14；超过 0.16  开始掉召回，0.30 时干净样本只剩 44/48）。所以 v1.8 保持 0.08 不动。
- **权重（keywords_score）才是主因**：2.0→3.0/3.5/4.0 后远场噪声与混响召回明显提升；4.5 起开始把「长毛龙猫需要经常梳毛」误判为唤醒，5.0 时干净样本反降，故取 4.0。
- **声调变体无效**：额外加 `l ǒng m āo…` / `l ōng…` / `l òng…`（及 `m áo`）变体，5 dB 噪声 42→41、混响不变或略降，徒增词条与竞争，不采用。
- **更大束宽**：paths 12 可再 +2~3 条（3.5/0.10 时 48/48/44/27/48），但 CPU 解码约多 28%（真机 util 43% → 预计 ~55%），且 hard_neg 命令误触 13→17、neg_short 19→21，综合不如只调权重，不采用。（v1.9 因语速/停顿语料收益明显，改为 paths 10 + 阈值 0.03，见下节。）
- **误触检查**：16 句单「龙猫」负样本 0 次唤醒误触；3 段 60 s 实录环境噪声（`amb1-3_p3.wav`）0 命中；`hard_neg` 中仅「龙猫龙猫龙」（完整包含唤醒词）与「龙猫猫」（仅晓晓音色）会命中唤醒，与基线相比仅多 1 条（h02），可接受。
- **命令词回归**：只改唤醒权重，tts 190/204、alias2 384/468 与 v1.6 完全一致；带噪命令噪声 10 dB 188→186、噪声 5 dB 183→182（各 -1~2 条边缘样本，因唤醒路径在束内占位略增），属于可接受取舍。

复现：
```bash
.venv/Scripts/python.exe m0_wake_gen.py && .venv/Scripts/python.exe m0_wake_mix.py
.venv/Scripts/python.exe m3_wake_eval.py --score 4.0 --thr 0.08 --paths 8 --amb
.venv/Scripts/python.exe m3_wake_eval.py --sweep --scores 2.0,3.0,3.5,4.0 --thrs 0.08 --paths-list 8
```

## 语速 / 停顿 / 口音鲁棒性（v1.9）

问题：实际召唤时人的语速会比 TTS 标准语速快或慢很多（连读、拖长音），音色也不止 8 种；v1.8 的语料只覆盖 -30%~+30% 语速。v1.9 把极慢/极快、句中停顿、台湾腔等纳入评测，并重新选参数。

新增语料（`m0_rate_gen.py` + `m0_rate_mix.py`，原始 165 条 → 11 组条件共 649 条）：
- **语速** `rate_*`（77 条）：11 个普通话音色（8 个大陆 + 3 个台湾腔：HsiaoChen / HsiaoYu / YunJhe）× 7 档语速（-60% / -45% / -30% / +40% / +55% / +70% / +90%）；5 种条件：干净、10 dB 粉噪、5 dB 粉噪、10 dB 人声背景、0.35 s 混响 + 10 dB 粉噪。
- **逗号停顿** `pause_*`（24 条）：8 音色 × 3 语速（-30/0/+30%）读「龙猫，龙猫」；干净 / 10 dB 粉噪 / 混响+10 dB。
- **静音间隔** `gap_*`（64 条）：两个「龙猫」之间插入 0.15 / 0.30 / 0.50 / 0.80 s 静音，8 音色 × 2 语速（0/+30%）；干净 / 10 dB 粉噪 / 人声背景 10 dB。
- 所有样本与 v1.8 同样先峰值归一到 -15 dBFS，再过 `dev_test/peakagc_proto.process`（= `AudioSource.preProcess`）。

结果（`m3_rate_eval.py`，649 条；旧唤醒集 240 条 / 负样本 / 实录环境用 `m3_wake_eval.py`）：

| 配置（score / thr / paths） | 新语料合计 /649 | 干净 | n10 | n5 | 混响 | 停顿 干净/n10 | 间隔 干净/n10 | 旧唤醒 /240 | hard_neg / neg_short | 实录环境 |
|---|---|---|---|---|---|---|---|---|---|---|

| 4.0 / 0.08 / 8（v1.8） | 467 | 75/77 | 61/77 | 58/77 | 54/77 | 24/24 · 20/24 | 61/64 · 50/64 | 212 | 13 · 19 | 0 |
| 4.0 / 0.03 / 8 | 486 | 76/77 | 67/77 | 62/77 | 57/77 | 24/24 · 21/24 | 61/64 · 53/64 | 213 | 13 · 19 | 0 |
| **4.0 / 0.03 / 10（v1.9 采用）** | **516** | **76/77** | **74/77** | **66/77** | **64/77** | **24/24 · 22/24** | **64/64 · 56/64** | **215** | **15 · 21** | **0** |
| 4.0 / 0.02 / 10（未采用） | 520 | 77/77 | 74/77 | 66/77 | 65/77 | 24/24 · 22/24 | 64/64 · 56/64 | — | 15 · 21 | 未测 |

关键结论：
- **语速跨度本身不是主要瓶颈**：v1.8 在干净条件下 -60%~+90% 也有 75/77（快读 +40~+90% 全中，漏的 2 条是极慢 -45%/-60%）；真正拉低召回的是「快/慢 + 10 dB 噪声/混响」的叠加。
- **束宽 10 对语速/停顿收益最大**：相比 p8，rate_n10 67→74/77、混响 57→64/77、间隔 n10 53→56/64；v1.8 时因旧语料只多 2~3 条且负样本 +4 未采用，这次在 649 条上多 +30 条，且命令词回归反而略升（tts 190→192/224、alias2 384→385/468），值得开启。
- **阈值 0.08→0.03**：再 +11 条（n10 61→67、混响 54→57），负样本不变；0.02 只多 4 条且离底更近，取 0.03。p9 的 hard_neg 反而 16（比 p10 的 15 多 1），不取。
- **p10 的代价**：hard_neg 13→15、neg_short 19→21（+4 条均发生在 LISTEN 窗口内、且都是命令词 `next` 被子串命中，如 h06/h09/negshort18/negshort21 的云希音色，非唤醒误触；唤醒误触只来自 h01「龙猫龙猫龙」（2 音色）与 h02「龙猫猫」（晓晓）共 3 条）；`neg_noise10` 0、`wake_neg`（16 句单「龙猫」×2）0 次唤醒、实录 `amb1-3` 0 命中。真机实测 `PERF`：p10 为 **43.5~44.5 ms/帧、util 43~44%**（v1.8 p8 为 42.0~42.6 ms、42%），CPU 代价很小。
- 剩余漏检：p10 下 rate_n10 仅漏 3/77（云扬 +90%、辽宁小北 -60% / +70%），rate_n5 漏 11/77（多为方言音色 + 极端语速），babble10 32/77（人声背景本身最难，旧集同条件也只有 26/48）。
- 真实人声单条样本（`dev_test/loud_wake.wav`）原速可唤；但用简单重叠相加人工变速后不稳，无法替代真人快读/慢读实测。

复现：
```bash
.venv/Scripts/python.exe m0_rate_gen.py && .venv/Scripts/python.exe m0_rate_mix.py
.venv/Scripts/python.exe m3_rate_eval.py --score 4.0 --thr 0.03 --paths 10 --neg
.venv/Scripts/python.exe m3_wake_eval.py --score 4.0 --thr 0.03 --paths 10 --amb --cmd
```

## 唤醒词候选对比：不采用「你好龙猫」（v1.9 评估）

疑问：「你好龙猫」会不会比「龙猫龙猫」辨识度更高？结论：**识别率（唤醒召回）更高，但抗误唤醒明显更差，保留「龙猫龙猫」**。评估脚本 `m4_hi_gen.py` / `m4_hi_mix.py` / `m4_hi_eval.py`。

离线语料（与 v1.9「龙猫龙猫」649 条同结构、同前级）：`你好龙猫` 11 音色 × 7 语速 + 「你好，龙猫」逗号停顿 + 「你好」/「龙猫」静音间隔；负样本 224 条 = 日常「你好…」句 16×2（干净/10 dB 各 32）+「你好，…龙猫…」同句分隔 12×2 + 近音短句 16×2（你好龙猫猫、你好熊猫、龙猫你好、你好聋猫…）+「龙猫…龙猫」同句分隔 12×2；后三类均有 10 dB 粉噪版本。

| 指标（score 4.0 / thr 0.03 / paths 10） | 龙猫龙猫（采用） | 你好龙猫 |
|---|---|---|
| 正样本 /649 | 516 | **570**（干净 77/77、n10 75/77、n5 73/77、babble 50/77、混响 76/77） |
| 负样本唤醒误触 /224 | **7** | **81** |
| ├ 日常「你好…」（无龙猫） | 0/64 | 0/64 |
| ├ 「你好，…龙猫…」同句分隔 | **0/48** | **35/48** |
| ├ 近音短句（你好熊猫等） | **3/64** | **41/64** |
| └ 「龙猫…龙猫」同句分隔 | 4/48 | 5/48 |

- 原因：KWS 允许关键词 token 之间隔着其他词，「你好」又是高频开头，于是「你好，我想买一个龙猫玩偶」这类极常见的句子直接命中；而且高 score 下「你好熊猫 / 你好小猫 / 你好老猫」等近音片段也会命中，甚至没有「你好」的「那只小龙猫」也触发。把权重降到 1.5/2.5 时误触仍有 38/51 条、召回 527/559；阈值提到 0.15/0.25 误触仍 80/79 条、召回反降。无法通过调参解决。
- 「龙猫龙猫」两遍重复的结构在自然语言中几乎不会出现，必须完整两遍龙猫才命中，单「龙猫」、你好…龙猫、你好熊猫都不触发，天然更“特异”。

真机声学回路实测（SN-DEMO-0001，媒体音量保持 5/15 未改动；用 `tinyplay` 在设备扬声器播放、设备麦克风拾音，逐条间隔 10 s 等 LISTEN 超时）：
- 龙猫龙猫（正式 v1.9）：正样本 4/5 命中（云希正常、云希 +70% 快读、晓晓 -60% 慢读、辽宁小北 +55% 方言；0.5 s 间隔版在 5/15 下声学回放电平偏低 -38 dB 未命中）；负样本 0/5 误唤（「你好，我想买一个龙猫玩偶」「你好，这只龙猫玩偶多少钱」「龙猫这部电影里，那只小龙猫特别可爱」「你好，请问现在几点了」「你好熊猫」）。
- 你好龙猫（临时测试包，参数相同）：正样本 4/4 命中（晓晓/云希正常、晓晓 +60% 快读、晓晓 -40% 慢读）；负样本 **4/5 误唤**（前两句「你好…龙猫…」、「龙猫…小龙猫」、「你好熊猫」均唤醒，仅「你好，请问现在几点了」不唤）。与离线结论逐条吻合。
- 测试包已卸载并恢复正式 v1.9（APK MD5 `0ef99ddc…` 核对一致，源码词表恢复为 `龙猫龙猫 :4.0 #0.03`），屏幕恢复息屏。

## 真机声学回路测试（v1.9 正式版「龙猫龙猫」）

方法：`dev_test/run_devtest.sh` 逐条 `su -c tinyplay` 播放（16k/mono/PCM16，全部统一峰值 -15 dBFS；媒体音量保持 5/15 未改动），经设备扬声器→麦克风→AGC→KWS 全链路；每条等 `VC: listen timeout -> idle` 后恢复息屏。结果表 `dev_test/devtest_v19_results.txt`（56 条首测 + 6 条复测）。

- 正向 **33/40 命中（82.5%）**；负向 **14/16 未误唤**，误唤 2 条均为「龙猫龙猫龙」（晓晓、云希）

| 分组（回放） | 命中 |
|---|---|
| A 干净：8 音色正常 8 条、语速 -60%~+90% 6 条、音高 ±20Hz 2 条 | **16/16** |
| B 逗号停顿「龙猫，龙猫」4 条 | **4/4** |
| B 静音间隔 0.15 / 0.30 / 0.50 / 0.80 s（晓晓/云希/晓伊，共 6 条） | **2/6**（0.30 s 晓晓、0.80 s 云希中；0.15 s 晓晓、0.15 s 晓伊、0.50 s 晓晓、0.50 s 云希漏，复测一致；离线该集 64/64） |
| C 衰减 -8 / -14 / -20 dB（模拟小声/远场，6 条） | **6/6** |
| D 10 dB / 5 dB 粉噪 4 条 | **4/4** |
| D 混响 10 dB 2 条 | **1/2**（晓晓 -30% 中，云希 +70% 漏，复测一致） |
| D 人声背景 10 dB 2 条 | **0/2** |
| E 负样本 16 条 | **2 误唤**（均 h01「龙猫龙猫龙」）；单龙猫 8/8、龙猫…龙猫分隔句 2/2、h02「龙猫猫」晓晓（复测 2 次）、短句 3/3 均不唤 |

- 干净 8 音色、快慢语速全域、音高偏移、小声衰减 20 dB（设备 AGC 拉起）均 100% 命中。
- 真机弱项：人声背景、混响+极快语速，以及静音间隔（离线 64/64，真机 2/6 且复测一致）。
- 测试窗口 `PERF kws avg=42.9~44.7 ms/frame util 43~44%`（束宽 10 与 v1.8 束宽 8 相当）。
- 设备恢复：屏幕 Asleep、媒体音量 5/15、`/data/local/tmp/dvtest2` 已删除、服务 pid 5054 运行中。

## 应用命名与图标（v2.0–v2.2）

- 应用名改为**龙猫语音助手**：`res/values/strings.xml`（`app_name`）、`MainActivity` 标题、`VoiceService` 通知渠道/标题；包名 `com.local.dingvoice`、签名与已存数据不变（覆盖安装）。
- 图标（v2.2 定稿，**取形不具象**，`dev_test/gen_icon_brand.py --pick O --write` 可复现；候选对比图 `dev_test/icon_brand_sheet.png`）：
  - **形**：只留龙猫的识别轮廓——两只圆立耳（`326,286,96,116,18°`）+ 宽脸超椭圆（`512,598,298,230,n=2.75`）拼成白色剪影，去掉眼睛、鼻子、嘴、耳内粉色等一切具象五官。
  - **语音记号**：脸中偏下用**负形**挖出三条圆头竖条（中 150、侧 86，宽 34 / 间距 30，透出底色的蓝），像均衡器/声波，替代具象的五官。
  - **分层设计感**：耳与脸之间沿脸轮廓外扩 10 px 的一圈与耳朵求交，作为**负形割缝**（耳朵浮在脸上），缝里不额外发光、透底；剪影上白下冰蓝渐变 + 青色轮廓辉光 + 柔和落影。
  - **底**沿用 v2.1 深蓝青对角渐变（`#1AA8CC → #1448BA → #060A26`）+ 径向青辉光 + 细噪点 + 内描边 + 两圈低透明涟漪；48 px 下割缝自然消失、只剩圆耳头 + 三竖条，仍可读。
  - 候选对比（`gen_icon_brand.py` 的 kind，`icon_brand_sheet.png` 从左到右）：M 负形声波透底 / M2 负形填深蓝 / N 珊瑚色声波 / **O 割缝+负形声波（定稿）** / P 割缝纯形 / N2 割缝+珊瑚声波。
- 图标（v2.1 上一版，`dev_test/gen_icon.py --variant J3 --write` 可复现）：
  - **底**：青→蔚蓝→深靛对角渐变（`#1AA8CC → #1448BA → #060A26`），头部后方青色径向辉光，四角暗角 + 细噪点颗粒 + 内圈 1 px 高光描边（圆角 21.9%）。
  - **主体**：白色超椭圆（n=2.7）宽脸 + 大圆耳（在约 24° 方向外张，耳/脸分开填充并做 10 px 柔和投影，形成"黏土分层"体积感）；脸部由上白到下冰蓝渐变。
  - **五官**：大号深靛椭圆眼（左上大高光 + 右下冰蓝小高光）、珊瑚色圆角倒三角鼻 + 小 "w" 嘴；耳内为暖珊瑚色上浅下深渐变。
  - **品牌符号**：暖珊瑚（`#FF8272`）作为强调色与冷蓝互补；头部外 3 圈半透明声波涟漪（半径 372/462/552，透明度递减）+ 轮廓青色辉光——把"语音助手"做成图形语言。
  - 共比较 9 个方案（A 原竖耳+两侧声波弧、B 宽脸+涟漪、C 混合、D 圆耳+超椭圆、E/F 加辉光/换强调色、H 径向声纹刻度环、J/J2 耳脸分层、J3 深底+珊瑚）后选定 J3；`--variant` 可复现各方案。
- 导出 `res/mipmap-{mdpi..xxxhdpi}/ic_launcher.png`（48/72/96/144/192），`AndroidManifest` 的 `android:icon="@mipmap/ic_launcher"`；预览拼图 `dev_test/icon_preview.png`（v2.2 定稿），候选对比 `dev_test/icon_brand_sheet.png`。

## 权限边界：非 root 与 root 能做什么（v2.0 评估）

| 能力 | 非 root（标准权限/用户一次性授权） | root | 当前实现 |
|---|---|---|---|
| 常驻聆听、离线 KWS、前台服务 | ✓ RECORD_AUDIO + FOREGROUND_SERVICE | ✓ | 非 root |
| 启动已装应用（音乐/投屏/番茄/设置） | ✓ `startActivity`（后台启动在 8.1 可用） | ✓ | 非 root |
| 播放暂停 / 上下一首 | ✓ `AudioManager.dispatchMediaKeyEvent` | ✓ | 非 root |
| 音量加减 / 静音 | ✓ `adjustStreamVolume(STREAM_MUSIC)` | ✓ | 非 root |
| 亮度加减 | ✓ 需 `WRITE_SETTINGS`（系统设置页一次授权） | ✓ | 非 root |
| 回桌面 | ✓ CATEGORY_HOME Intent | ✓ | 非 root（root 仅兜底） |
| 唤醒亮屏 | ✓ `SCREEN_BRIGHT_WAKE_LOCK\|ACQUIRE_CAUSES_WAKEUP`（已弃用但 8.1 真机可用） | ✓ `input keyevent 224` 兜底 | 非 root 为主 |
| 息屏 / 锁屏 | △ 需一次性激活**设备管理器**（DeviceAdmin `lockNow()`）；8.1 无 `GLOBAL_ACTION_LOCK_SCREEN`（API 28+），无障碍不适用 | ✓ `input keyevent 26` | 目前用 root |
| 关机 | ✗ 普通应用无公开 API（`ACTION_REQUEST_SHUTDOWN` 需系统签名；设备管理器只有 `reboot()` 且要 DeviceOwner） | ✓ `reboot -p` / `svc power shutdown` | 目前用 root |
| 重启 | △ 仅 Device Owner（`adb dpm set-device-owner` 一次性，需设备无账号） | ✓ `reboot` | 未开放 |
| 电池白名单 | ✓ 系统弹窗 `ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` | ✓ `dumpsys deviceidle whitelist +pkg` | 先 root，失败弹窗 |
| 悬浮窗 | ✓ `SYSTEM_ALERT_WINDOW`（appops） | 同 | 非 root |
| 开机自启 | ✓ BOOT_COMPLETED（须先手动启动一次） | 可写系统分区 | 非 root |
| 任意按键/触摸注入 | ✗（`input` 仅 shell/root；无障碍服务可做部分点击但需用户开启） | ✓ `input keyevent/tap/text` | root 仅兜底 |
| 任意 shell、改系统设置、杀进程、静默装应用、读系统文件 | ✗（例外：adb 一次性 `pm grant` 可给 `WRITE_SECURE_SETTINGS`、`DUMP` 等 development 权限） | ✓ | 当前只用了白名单命令 |

结论：语音核心链路（唤醒、识别、应用/媒体/音量/亮度/回桌面/亮屏）**不依赖 root**；真正依赖 root 的只有「关机」「息屏」和「兜底按键注入」。无 root 设备的替代：息屏改用设备管理器 `lockNow()`；关机无法替代（只能提示或改为锁屏）；电池白名单/录音/悬浮窗/写设置走系统弹窗授权。

## 能力框架：commands.json + DSL + 能力分级（v2.3 已实现）

> 完整说明见 `dev_guide.md`（含加命令示例、DSL 参考、广播用法、新设备移植 8 步与验收清单）。

- **注册表** `assets/commands.json`（单一数据源）：`wake`（唤醒词/权重/阈值）+ `apps`（应用别名：pkg + name）+ `commands[]`（`id / label / cat / say[] / actions[] / cap / risk / note`）。当前 16 条命令 / 52 种说法（v2.6）；**词表生成与动作执行读同一份 JSON**，加词只需改 JSON。
- **词表生成** `m1_gen_keywords.py`：`commands.json → keywords_raw_v23.txt → text2token(ppinyin) → keywords.txt`（与 v1.9 keywords.txt 逐字节一致；改词后 `python m1_gen_keywords.py && bash build.sh`）。
- **动作 DSL**（`CommandExecutor` 逐条解释，遇失败即停）：`media.key <play_pause|next|prev|stop>`、`volume.delta|set <流> <值>`、`brightness.delta|set <值>`、`app.launch <apps键|包名>`、`app.launchName <名称>`、`home`、`screen.off`、`screen.wake`、`power.shutdown|reboot`、`beep <ok|err|wake|arm>`、`listen`、`shell <命令>`（仅 root）。
- **能力分级与降级**：`screen.off` 有 root 走 `input keyevent 26`，无 root 自动降级设备管理器 `lockNow()`（`res/xml/device_admin.xml` 仅 force-lock）；`power.*`/`shell` 需 root，无 root 时返回失败并播失败音；`brightness.*` 缺 `WRITE_SETTINGS` 时返回失败并写日志；`home` 失败兜底 root keyevent 3。
- **安装引导卡**（主界面左上）：6 项 = 录音权限 / 悬浮窗 / 修改系统设置 / 电池白名单（基础 4）+ 设备管理器 / Root 权限（完整能力 2）。每项显示 ✓/✗ + 按钮（授权 / 去开启 / 去激活 / 申请）；Root 按钮执行 `su -c id` 触发授权弹窗（`Root.probe()`），不自动弹。底部显示广播 token。
- **非语音入口** `CmdReceiver`（导出广播，token 校验；`risk≠safe` 需 `--ez confirm true`）：
  - `am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver --es token <TOKEN> --es id play_pause`
  - `... --es line "volume.delta music 1"`；`... --ez status true`（查询 state/engine/root/admin）
  - 已实测：bad token 拒绝、status、`home -> ok`、`shutdown` 未带 confirm 被拒、`line "volume.delta music 0" -> ok`。
- **仍为规划（未实现）**：局域网 HTTP `ControlServer`（8765，Home Assistant/Tasker）、`AlarmManager` 定时触发、`files/custom_keywords.txt` 免重打包自定义说法（含带参数 id 如 `vol_set:50`）、LISTEN 窗口流式 ASR 槽位解析（「音量调到 50」「打开 XX」）。1GB 设备先实测内存/延迟再决定。

## 唤醒亮屏（v1.7）

- 触发时机：`VoiceService.enterListen()`（语音唤醒或点悬浮球进入聆听时都会调用，屏幕已亮则直接返回）。
- 实现（`VoiceService.wakeScreen()`）：
  - `PowerManager.isInteractive()` 判断，屏幕已亮不做任何事；
  - 熄灭时取 `SCREEN_BRIGHT_WAKE_LOCK | ACQUIRE_CAUSES_WAKEUP | ON_AFTER_RELEASE`（tag `dv:screen`），`acquire(2500)` 自动释放；之后按系统息屏超时（本机 120 s）计时；
  - 1.2 s 后若仍非交互状态，用 root `input keyevent 224`（KEYCODE_WAKEUP，只唤醒不切换）兜底——兼容个别 ROM 忽略应用唤醒锁的情况；
  - 日志：`VC: screen wake by wake` / `by tap`，兜底时 `VC: screen wake fallback keyevent 224`。
- 本机 `lockscreen.disabled=1`（无锁屏），亮屏后直接回到之前的界面，不会停在锁屏页；不需要额外权限（`WAKE_LOCK` 原本已声明）。

## 交互与可靠性

- **聆听窗口**：唤醒/点悬浮球后 8 秒；期间检测到人声（v1.5：帧电平 > max(-54 dB, 跟踪底噪+6 dB)）则顺延到「当前时间 + 1.2 秒」，总上限 16 秒（日志 `listen extended by speech`）。
- **关机两步确认（v1.3 修正）**：确认窗口 6s → **8s**；确认阶段说「确认 / 确定 / 确定关机 / 确认关机」或**再说一次「关机」**都确认（此前说快了先命中「关机」会被当成取消），其他命令词才取消并播失败音。
- **悬浮球**：点一下进入聆听/再点取消；长按开主界面；可拖动，松手吸附最近左右边缘，位置写入 `Prefs`（`ball_x/ball_y`）重启后恢复。
- **调试隔离**：`Probe/Rec/RateTest` 运行期间不再被前台恢复抢占麦克风（`extBusy`）。
- **主界面（v2.8 视觉改版）**：顶部墨青渐变 Hero（图标/标题/版本/作者 + 状态胶囊 + 电平条）；横屏双栏（左：安装引导〔全部完成后自动收起〕、运行状态磁贴 + 最近命中横幅、开关、灵敏度说明、三个操作按钮；右：按分类分组的指令表〔每条命令一枚标签〕、深色终端面板日志）。v1.3 移除了失效的全局阈值/加成滑块（识别参数已按词固化在词表里），改为静态说明。
- **常驻通知**：显示当前状态（加载中/待命/聆听中/等待确认），带「立即聆听」操作按钮，点击打开主界面。
- **进程与自启**：前台服务（START_STICKY）+ 电量白名单；BOOT_COMPLETED 自启；进程被强杀后由系统 1 秒内拉起并自动重载模型。

## 离线评测结果（TTS 语料，`m1_eval13.py`）

| 语料 | v1.2 词表（22 词，paths=4） | **v1.3 词表（61 词，paths=8）** |
|---|---|---|
| 原有 17 词纯净 tts（204） | 199 = 97.5% | **202 = 99.0%** |
| 15 dB 噪声（204） | 188 = 92.2% | **200 = 98.0%** |
| 10 dB 噪声（204） | 185 = 90.7% | **200 = 98.0%** |
| 5 dB 噪声（204） | 181 = 88.7% | **194 = 95.1%** |
| v1.1 别名语料 alias（60） | 58 = 96.7% | **59 = 98.3%** |
| v1.3 新别名语料 alias2（468） | — | **467 = 99.8%**（阈值 0.12 时 468 = 100%） |
| 无关负样本 neg（20 句 × 10/15 dB） | 0 误触 | **0 误触** |
| 难负样本 hard_neg（40，含命令词子串） | 7 次 | 17 次 → **v1.6 为 12 次**（子串命中，如「播放器在哪里」→播放；只在唤醒后 8 秒窗口内有效） |
| 日常语境短词 neg_short（48，v1.6 新增） | — | 61 词 41 次 → **53 词 19 次** |

参数对比（`m0_audio/kwvar/`）：召回主要来自 **max_active_paths 4→8**（10 dB：p4 92.2% → p8 97.5%）；阈值 0.12/0.14/0.16 的差别在 1~3 条以内，最终取 **0.14** 兼顾抗噪（0.14 相对 0.12 仅少 1 条 alias2 / 2 条 10dB，但阈值高 17%）。详见 `model_eval.md` §8。

## 真机实测数据（SN-DEMO-0001，Android 8.1）

| 项目 | 结果 |
|---|---|
| 设备 ABI | 纯 32 位 armeabi-v7a（APK 仅带 v7a） |
| 模型加载 | 10.3–11.0 秒（后台加载，启动时提示音/界面不阻塞） |
| 解码耗时（v1.3: paths=8, threads=2） | 平均 **43.6 ms / 100ms 帧，占用 43%**（单线程时 57ms / 57%）；日志 `PERF kws avg=... util=...` |
| 采集通路 | `VOICE_RECOGNITION` 16k 单声道请求 → HAL 实际返回 ~127k–128k fps 的 8 路交错流；解交织取相位 3 后还原为 16k 实时流 |
| 真实语音 | 用户实测命中：唤醒+`息屏`、`打开投屏`、`打开音乐`、`暗一点`、`回桌面`；唤醒后 8 秒内说话、连说（无间隔）离线验证 30/30 |
| 真机静默环境 | 3 段 60s 环境录音（-66~-67 dB）离线回放：阈值 0.12/0.14/0.16 均 **0 误触发**；实机静默观察 4 分钟 0 误触发 |
| 提示音（v1.4） | Kenney CC0 音效经媒体流播放，完全跟随媒体音量（调试版实测 demo 峰值：音量1/15≈-55 dB、5/15≈-37 dB、9/15≈-21 dB；最终版再低约 4.8 dB）；应用不再调用 setStreamVolume（dumpsys 无记录）；demo 期间 0 次误触发 |
| 权限/root | 录音、悬浮窗、写设置、白名单均 ✓，Root 可用 |
| 通知 | 常驻通知 actions=1（立即聆听），状态文案正确 |

## 代码结构

```
src/com/local/dingvoice/
  MainActivity.java     双栏主界面：安装引导卡(6 项授权 + Root 申请 + 广播 token)/状态/开关/按钮/指令表(注册表生成)/日志
  VoiceService.java     前台服务 + 状态机（IDLE / LISTEN 8~16s / CONFIRM 8s）+ 动态通知 + 延窗 + 白名单；v2.5 oneshot 回溯、4 s 沉默提示、麦克风健康自检
  AudioSource.java      16k 单声道 PCM16，50 ms 帧；8 路交错解交织取相位 3；KWS 前级峰值包络 AGC（-12 dBFS/+32 dB/4 s）+ 限幅；v2.5 另存 1 s AGC 后预缓存环供 oneshot 回溯
  KwsEngine.java        sherpa-onnx KeywordSpotter（assets 模型，paths=10 / threads=2）+ PERF 耗时日志 + v2.5 KWS 通道 +3 dB 增益 / replay 标记
  CommandExecutor.java  动作 DSL 解释器（media.key/volume.*/brightness.*/app.launch(Name)/home/screen.*/power.*/beep/listen/shell）+ 能力降级 + 关机确认
  CommandRegistry.java  读取 assets/commands.json（命令/说法/动作/能力/风险/应用别名）
  CmdReceiver.java      非语音入口：导出广播（token 校验，risk≠safe 需 confirm）
  Caps.java LockAdmin.java  权限/能力探测；设备管理器（无 root 时 lockNow 息屏）
  FloatingMic.java      悬浮球（点=听/取消，长按=主界面，拖拽贴边并记忆位置，倒计时环 + v2.4 人声脉冲环 / 绿红白闪环 + v2.5 琥珀轻提示环）
  Beep.java             Kenney CC0 提示音 PCM（assets/sfx：wake1-3/ok/err/arm/heard/prompt）经媒体流 AudioTrack 播放；完全跟随媒体音量，不改写音量；v2.5 随机应答音 + busy() 播放联动
  Prefs.java            配置 + 最近命中 + 悬浮球位置（全局 thr/score 已不再生效，保留字段兼容旧数据）
  Root.java             su 执行（state/granted/probe 申请/execSync）；Logs.java 环形日志；BootReceiver.java 开机自启
  Probe.java Rec.java RateTest.java   调试用：采集探测 / 设备端录音 / 采样率测速
assets/model/           int8 三件套 + tokens.txt + keywords.txt
assets/sfx/             提示音 PCM：wake1/wake2/wake3/ok/err/arm/heard/prompt.pcm（Kenney confirmation_001/002/003/004、question_003、select_001、question_002；err 为 v2.8 自合成柔和下行双音，48k mono 16bit）+ CC0 许可
assets/commands.json    命令注册表（v2.3 单一数据源：16 命令/53 说法 + apps 别名）
assets/keywords_raw_v23.txt / keywords.txt
m1_gen_keywords.py      commands.json → keywords_raw_v23.txt → keywords.txt（text2token + 调=tiáo 修正 + 别名标记）
m1_eval13.py            离线评测（按目录统计召回/错配/误触，支持 paths 参数）
m0_alias2_gen.py        v1.3 新别名 TTS 语料生成（39 说法 × 4 音色 × 3 语速 = 468 条）
dev_test/               真机测试截图、录音、环境噪声样本（amb1-3）、实验脚本（amb_eval.py/exp_glue.py/peakagc_proto.py/agc_proto.py/comp_proto.py）
libs/ third_party/      原生库与 AAR 依赖
```

## 待办 / 建议

1. 用户实测确认新别名（如「下一首」→「切歌」、「暂停」→「继续」等）与真机语音自然度；命中日志会显示具体说法，可据此继续增删别名或微调逐词阈值。
2. 媒体播放中唤醒与命令（Dsub 正在播放时说「龙猫龙猫」→「下一首/暂停」）需要人声实测确认。
3. 息屏状态下语音唤醒「亮一点」亮屏 + 调亮度需实测确认。
4. 真机若仍偶发环境误触发，可把 `assets/commands.json` 的 `defaults.threshold` 由 `0.14` 提到 `0.16~0.18` 后 `python m1_gen_keywords.py && bash build.sh`（离线召回仅降 1~2 条 / 204）。
5. 提示音大小现在直接跟媒体音量走：按机身音量键即可；若要整体改基准响度，改 `Beep.GAIN`（0.5~0.8）后重新 `build.sh`。
6. 远场前级参数（v2.3：`AudioSource.PRE_TARGET_DB=-12`、`PRE_MAX_DB=32`、释放 4 s）已在低电平远场语料 + 实录噪声上验证；若真机在很吵环境仍嫌抬噪或不够灵敏，按 `dev_test/farfield_exp*.py` 方法重扫后调整。
7. v2.3 待用户真机确认：安装引导 6 项跳转是否顺手；Root 已授权（本次测试进程显示 `probe -> granted`）；远场小声/远距离唤醒体感是否改善；无 root 设备（未实测）可试「设备管理器」激活后说「息屏」。
8. **v2.4 待用户真机确认（本次未主动放音/改音量）**：① 唤醒/命令命中是否与 v2.3 持平（50 ms 帧离线对比 47/64 持平，真机需人声确认）；② 反馈手感：唤醒音 → 说命令 → 白闪 / 轻点「heard」→ ok+绿闪 是否清晰、是否觉得「heard」太吵或太轻；③ 悬浮球人声脉冲是否跟手；④ 日志里 `CMD: exec <id> ok Nms` 可看各命令实际耗时（启动 App / root 操作 ms 级）。
9. 后续可选：`ControlServer`（HTTP）、AlarmManager 定时、custom_keywords 热加载、ASR 槽位（见 `dev_guide.md` §10）；A 侧命令词同音兜底（类似 B 的 pypinyin 规则）暂未做，A 仍靠 KWS 词表内说法。
10. **v2.5 待用户真机确认（本次未主动放音/改音量）**：① KWS +3 dB 增益后唤醒/命令命中是否提升或持平、是否出现新的环境误触（若误触增多，把 `KwsEngine.KWS_GAIN_DB` 降回 0 或 1.5 后重构建）；② oneshot：「龙猫龙猫 打开设置」一口气说完能否直接执行（日志出现 `VC: oneshot replay 500ms` 与 `HIT: oneshot replay wake dup ignored` 属正常）；③ 4 s 沉默提示音（下行轻音 + 琥珀环）是否柔和、是否需要再轻；④ 三个唤醒音随机是否自然（`BEEP: wake1/wake2/wake3 played`）；⑤ 主界面「麦克风 正常」与日志 `MIC: diag=...`。
11. **v2.6 待用户真机确认**：① 说「龙猫龙猫 播放音乐」是否打开 Dsub2000（日志应为 `HIT: open_music__播放音乐` → `CMD: exec open_music ok`）；② 暂停 / 暂停播放 / 继续播放 / 停一下 / 听音乐 / 打开音乐 是否照旧；③ 已知取舍：「播放」「开始播放」单独说不再响应（它们必然截断「播放音乐」），续播请说「继续播放」或「暂停播放」；④ KWS 增益仍为 +3 dB（4 dB 在设备实录最静段会出现「关机」底噪幻觉，未采用）；⑤ 若后续想再收紧干扰句误触（「暂停营业」→暂停、「我想听音乐会」→听音乐），可在 `commands.json` 去掉对应说法后重生成词表（离线 `dev_test/plan_test_v26.md` 有数据：分别少 1 个真命令命中）。
