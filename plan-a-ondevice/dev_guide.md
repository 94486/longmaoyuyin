# 龙猫语音助手 · 二次开发与移植指南（v2.8）

> 面向：想在这套代码上**加命令 / 换唤醒词 / 移植到其它 Android 音箱或开发板**的人。
> 读完应能回答三件事：命令怎么加（不改 Java）、能力怎么分级（无 root 能用多少）、换设备要改哪几处。

## 1. 设计边界

- 纯离线、单 APK：Android 8.0+（`minSdk 26`，`targetSdk 27`），ARM（当前打包 `armeabi-v7a`），不依赖云服务、不依赖 Google 服务。
- 唤醒 + 命令都走 sherpa-onnx **KeywordSpotter**（zipformer2 int8，ppinyin tokens），一台 4×A35 / 1GB 的设备可实时（v2.4 起 50 ms 帧，约 21 ms / 帧，util ≈ 42%）。
- **能力分层**：`base`（普通权限）→ `perm`（系统设置页一次性授权）→ `admin`（设备管理器）→ `root`（su）。功能优先用低层实现，不可用时自动降级或在引导页提示。
- 不追求做成通用固件；换设备只需替换少量配置 + 重标唤醒参数，其余代码通用。

## 2. 代码地图（`src/com/local/dingvoice/`）

| 文件 | 职责 |
|---|---|
| `VoiceService` | 常驻前台服务：状态机 `IDLE → LISTEN(8s，可延到 16s) → CONFIRM(8s)`、唤醒亮屏、通知、悬浮球、电池白名单、诊断任务（PROBE/REC/RATE）；v2.5 oneshot 回溯 500 ms、4 s 沉默提示（`LISTEN_PROMPT_MS`）、唤醒音窗口 450 ms 防回响（`WAKE_GUARD_MS`）、麦克风健康自检（`sMicDiag`） |
| `AudioSource` | 16k/mono/PCM16 采集线程（50 ms 帧）；TDM 交错自动检测（`deint`）；**KWS 前级**：峰值包络 AGC（-12 dBFS 目标 / +32 dB / 4 s 释放）+ ±0.99 限幅；保留 4 s 原始环形缓冲供误触落盘；v2.5 另存 1 s AGC 后预缓存环供 oneshot 回溯（`requestReplay` → `Sink.onReplay`） |
| `KwsEngine` | sherpa-onnx KeywordSpotter 封装（`assets/model/`，束宽 10，2 线程）；v2.5 KWS 通道独立增益 +3 dB（`KWS_GAIN_DB`，统一在 `feed()` 施加并限幅）+ `replay` 标记（oneshot 回溯帧） |
| `CommandRegistry` | **读取 `assets/commands.json`**：命令（id / 说法 / 动作 / 能力 / 风险 / 分组）+ 应用别名表 |
| `CommandExecutor` | **动作 DSL 解释器**：`id → actions[] → 逐条执行`；含能力降级（如 `screen.off` 无 root 走设备管理器）与关机确认窗口 |
| `CmdReceiver` | 非语音入口（导出广播，token 校验）：`am broadcast -a com.local.dingvoice.CMD ...` |
| `Root` | `su -c` 执行器：`state`（未检测/不可用/可用）、`probe()` 申请并检测、`exec()` 异步、`execSync()` 同步 |
| `Caps` / `LockAdmin` | 权限/能力探测（录音、悬浮窗、写设置、电池白名单、Root 文本、设备管理器） |
| `FloatingMic` | 可拖动悬浮球（点=聆听/取消，长按=主界面） |
| `Beep` | 4 个提示音（Kenney CC0，`assets/sfx/*.pcm`），`AudioTrack` 48k，走 `USAGE_MEDIA` 跟随媒体音量 |
| `MainActivity` | 主界面（横屏双栏）：安装引导卡、运行状态、两个开关、按钮、指令表（由注册表生成）、60 条日志 |
| `Prefs` | 轻量配置（唤醒开关/悬浮球/球坐标/最近命中/广播 token） |
| `Logs` / `Probe` / `Rec` / `RateTest` | 环形日志（60 条）与设备端诊断工具 |

## 3. 运行链路

```
AudioRecord(16k mono PCM16，HAL 交错时按 8 路解交织取相位 3)
  → 100ms 帧 → AudioSource.preProcess（峰值 AGC + 限幅，只改送 KWS 的样本；LVL/dB 仍是原始电平）
  → KwsEngine（KeywordSpotter）命中 @id → VoiceService.handleKeyword
      IDLE   ：只认 wake → enterListen（亮屏 + 唤醒音 + 8s 窗）
      LISTEN ：命令 id → CommandExecutor.execute(id) → 执行 + 成功/失败音 → IDLE
               「关机」→ CONFIRM(8s) → 确认关机/关机 → CommandExecutor.doShutdown()
      CONFIRM：其他任何词取消（失败音）
  → CommandExecutor：CommandRegistry.find(id) → actions[] → DSL 逐个执行 → 写 CMD 日志
```

## 4. 命令注册表 `assets/commands.json`

字段：

| 字段 | 说明 |
|---|---|
| `defaults` | 命令词默认 `weight`（1.6=关键词加成 `:1.6`）与 `threshold`（0.14=`#0.14`） |
| `wake` | 唤醒词：`id`、`say[0]`、`weight`（4.0）、`threshold`（0.03） |
| `apps` | 应用别名表：`键 → {pkg, name}`；`pkg` 为空或未安装时回退按 `name` 模糊匹配已安装应用 |
| `commands[]` | `id`（KWS 命中 id）、`label`、`cat`（界面分组：系统/媒体/显示/应用）、`say[]`（中文说法）、`actions[]`（DSL 动作，按序执行）、`cap`（所需能力，元数据）、`risk`（`safe` / `confirm` / `dangerous`）、`note` |

**加一条命令（零 Java 改动）**——例：打开计算器，说法「打开计算器 / 计算器」：

```json
{"id": "open_calc", "label": "计算器", "cat": "应用",
 "say": ["打开计算器", "计算器"], "actions": ["app.launchName 计算器"],
 "cap": "base", "risk": "safe"}
```

```bash
python m1_gen_keywords.py   # commands.json → assets/keywords_raw_v23.txt → assets/keywords.txt（text2token + 多音字修正）
python m1_eval13.py --keywords assets/keywords.txt --tag calc --thr 0.25 --score 1.0 --paths 10 \
       --sets tts,tts_noise10,alias2,neg_noise10     # 可选：回归
bash build.sh                # 打包 app.apk
```

流程类 id（如 `confirm_shutdown`）由状态机处理，`actions` 留空即可。改唤醒词：改 `wake.say` 与 `apps`/词表后同样流程，但阈值/权重需重新评测（见 §7）。

## 5. 动作 DSL（`CommandExecutor`）

一行一个动作，第一个词为动词；`actions` 按顺序执行，某个失败即停止并返回失败（上层播失败音）。

| 动作 | 参数 | 能力 | 说明 |
|---|---|---|---|
| `media.key` | `play_pause｜next｜prev｜stop` | base | `AudioManager.dispatchMediaKeyEvent` |
| `volume.delta` | `<music｜ring｜alarm｜system> <±n>` | base | 步进调音量 |
| `volume.set` | `<流> <0..max>` | base | 绝对值（`mute` 用 `volume.set music 0`） |
| `brightness.delta` / `brightness.set` | `<±n>` / `<n>` | perm:WRITE_SETTINGS | 10..255，缺权限失败 |
| `app.launch` | `<apps 键 或 包名>` | base | 先按 apps 表 pkg，失败回退 name 模糊匹配 |
| `app.launchName` | `<名称>` | base | 桌面应用 label 精确→包含匹配 |
| `home` | — | base | HOME Intent；异常时 root `input keyevent 3` 兜底 |
| `screen.off` | — | root 或 admin | 有 root 用 `input keyevent 26`；否则设备管理器 `lockNow()` |
| `screen.wake` | — | base | `SCREEN_BRIGHT_WAKE_LOCK｜ACQUIRE_CAUSES_WAKEUP` 2.5 s |
| `power.shutdown` / `power.reboot` | — | root | `reboot -p \|\| svc power shutdown` / `svc power reboot` |
| `beep` | `ok｜err｜wake｜arm` | base | 播提示音 |
| `listen` | — | base | 进入聆听窗口（等同点悬浮球） |
| `shell` | `<命令原文>` | root（高危） | `su -c`；广播入口对 `risk != safe` 的命令默认拒绝 |

## 6. 能力分级、安装引导与 Root

主界面顶部「安装引导」卡实时显示状态（✓/✗）与按钮，进度 = 基础 4 项 + 完整 2 项：

| 项 | 层级 | 作用 | 按钮行为 |
|---|---|---|---|
| 录音权限 | 基础 | 必需，否则无法聆听 | 运行时弹窗 |
| 悬浮窗 | 基础 | 悬浮球（可选） | 跳 `ACTION_MANAGE_OVERLAY_PERMISSION` |
| 修改系统设置 | 基础 | 语音调亮度（`WRITE_SETTINGS`） | 跳 `ACTION_MANAGE_WRITE_SETTINGS` |
| 电池白名单 | 基础 | 防止后台被停 | 有 root 静默加白名单，否则弹系统对话框 |
| 设备管理器 | 完整（可选） | 无 root 时说「息屏」用 `lockNow()` | 跳 `ACTION_ADD_DEVICE_ADMIN`（仅 force-lock） |
| Root 权限 | 完整（可选） | 关机 / 息屏 / 亮屏·HOME 兜底 / 白名单 | `su -c id` 触发授权弹窗；结果写 `Root.state` |

- 无 root 的能力矩阵：除「关机」外全部可用（息屏改设备管理器；亮屏主路径本来就是 WakeLock）。
- Root 申请是**用户主动点按钮**才触发（不自动弹），状态显示在引导卡与状态行。
- 首次安装（adb 可代劳前 3 项）：
  ```bash
  adb shell pm grant com.local.dingvoice android.permission.RECORD_AUDIO
  adb shell appops set com.local.dingvoice SYSTEM_ALERT_WINDOW allow
  adb shell appops set com.local.dingvoice WRITE_SETTINGS allow
  adb shell dumpsys deviceidle whitelist +com.local.dingvoice
  ```

## 7. 非语音入口（广播）

`CmdReceiver`（导出）：必须带 `token`（引导卡底部可复制，也存于 `shared_prefs/dv.xml` 的 `token`）。

```bash
ADB="adb -s <序列号>"
# 执行命令 id（安全级）
$ADB shell am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
     --es token <TOKEN> --es id play_pause
# 直接执行 DSL
$ADB shell am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
     --es token <TOKEN> --es line "volume.delta music 1"
# 高风险管理命令（关机等 risk=confirm/dangerous）需显式 confirm
$ADB shell am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
     --es token <TOKEN> --es id shutdown --ez confirm true
# 查询状态
$ADB shell am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver \
     --es token <TOKEN> --ez status true
```

结果写识别日志（`CMD [bc] ...`）与 logcat（`DingVoice`）。⚠️ 不要广播 `shutdown` 做日常重启测试；`shell` 动词仅 root 且受 token 保护。

## 8. 评测与调参工具链

- 语料：`m0_audio/`（`tts`、`alias2`、`neg_*`、`hard_neg`、`rate_*` 649 条语速/停顿/间隔、`wake_*`、`raw_rate/wakerate` 77 条原始唤醒）。
- 关键词评测：`m1_eval13.py`（按目录统计命中/错配/漏检/误触发）；唤醒专项 `m3_rate_eval.py`、`m3_wake_eval.py`。
- **远场前级实验**（v2.3 新增）：`dev_test/farfield_exp.py`（前级消融：高通/预加重/谱减/AGC）、`farfield_exp2.py`（低电平远场 + AGC 参数扫描）、`farfield_exp3.py`（释放时间与 makeup 细扫）、`farfield_neg_check.py`（强 makeup 下环境噪声/小声负样本误触检查）。
- 真机：主界面「测试提示音/重载模型」；`dev_test/run_devtest.sh`（回放 56 条语料到设备扬声器→麦克风，截图式日志在 `dev_test/live_v19.log`）；`Probe/Rec/RateTest` 由 `am start --ez probe true` 等触发（见 `MainActivity.handleIntent`）。
- 查误触：`files/false_hits/*.wav`（IDLE 命中时落盘的 3 s 原始音频）与 `logcat -s DingVoice` 的 `HIT:` / `VC:` / `CMD:` / `LEVEL`。

## 9. 新设备移植步骤

1. **硬件/系统**：Android 8.0+，ARM（v7a 直接跑；arm64 需按 `build.sh` 注释换 `libs/arm64-v8a/libsherpa-onnx-jni.so` 与 ort arm64 so），RAM ≥ 1 GB，APK 可侧载。
2. **装包与授权**：`adb install`；主界面安装引导逐项授权（或 §6 的 adb 命令）。
3. **应用别名**：改 `assets/commands.json → apps`（没有对应应用就删掉 `open_*` 命令与其说法，重生成词表）。
4. **音频通路**：看 `DingVoice` 日志 `AUD: open ... deint=true/false`：
   - 正常 HAL（约 16k 样本/秒）自动直通；
   - 若采样率异常（如 8k/48k 或 TDM），用 `Rec` 录一段原始流分析后调整 `AudioSource` 的采样率/解交织（一般是改 `SAMPLE_RATE`、`INTERLEAVE`、`PICK_PHASE`）。
5. **唤醒标定**：用目标机的扬声器→麦克风回放 `m0_audio/rate_*` / 真人语料，记录命中率后调 `keywords.json` 中 wake 的 `weight/threshold`（当前 4.0 / 0.03 / 束宽 10）；远场小声为主时再回头调 `AudioSource` 的 `PRE_TARGET_DB/PRE_MAX_DB`（见 §8 脚本）。
6. **root（可选）**：`Root.probe()` 可用则「关机/息屏」直接工作；无 root 时息屏走设备管理器。
7. **验收清单**：开机自启、息屏后唤醒亮屏、8 s 窗口（说话自动续到 16 s）、关机两步确认、媒体键/音量/亮度、悬浮球、通知「立即聆听」、广播入口、`false_hits` 目录可写。

## 10. 已知限制与路线

- 只支持「唤醒 + 单条关键词命令」；带参数句子（音量调到 50 / 第 3 首）需要 LISTEN 窗口内流式 ASR + 槽位解析（未做；1GB 内存需先实测）。
- 广播入口已做；局域网 HTTP（`ControlServer`）、`AlarmManager` 定时触发、`custom_keywords.txt` 免重启自定义说法、完整 `commands.json` 导入导出仍只在设计稿。
- `targetSdk 27`：Android 10+ 的分区存储/后台启动/精确闹钟等未适配；无 Gradle / 单测 / CI（aapt+javac+dx+apksigner 脚本）。
- 无 TTS（只播 4 种提示音）；无多轮对话；无在线模型更新（换模型需重打包 `assets/model/`）。
- 声学弱项：人声背景（babble）、混响+极快语速、极低信噪比 0 dB 的深远场（v2.3 已把 0 dB 深远场从 27/77 提到 39/77，5 dB 深远场 50→64/77）。
