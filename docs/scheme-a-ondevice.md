# 方案 A 说明书：端侧全离线语音控制（现行 v2.5）

> 定位：**一个 APK 解决全部问题**——唤醒、命令识别、执行都在叮当本地完成，不依赖网络、不依赖任何服务端。
> 本研究仓库中的工程目录：`plan-a-ondevice/`；详尽文档见 `plan-a-ondevice/README.md`（能力与演进）、`dev_guide.md`（二次开发/移植）、`model_eval.md`（评测）。

## 1. 已定边界

| 项 | 取值 |
|---|---|
| 设备 | 叮当 `SN-DEMO-0001`：Android 8.1（API 27）/ MT8167 / 1 GB RAM / 32 位 armeabi-v7a / 已 root / 无锁屏 / 屏幕可熄灭 |
| 包名 / 版本 | `com.local.dingvoice`，v2.5（versionCode 16，versionName 2.5） |
| 唤醒词 | 「龙猫龙猫」，常驻监听；也可点悬浮球直接进入聆听 |
| 识别方式 | 端侧 sherpa-onnx KWS 固定词表（16 条命令 / 53 条词条，含唤醒词） |
| 识别语料 | 仅支持词表内说法，不支持自由长句 / 开放 ASR |
| 网络 | 不需要（完全离线） |
| 依赖 | 录音权限（必需）+ 悬浮窗 / 写设置 / 电池白名单 / 设备管理器 / Root（逐级增强，见 §5） |

## 2. 运行链路

```
麦克风 ──AudioSource(16 kHz, TDM deint, peakAgc -12dB/+32dB/4s)──► sherpa KWS
                                                                       │
              ┌──────────── 命中「龙猫龙猫」(wake, weight 4.0/thr 0.03) ─┘
              ▼
        VoiceService 状态机：IDLE ──wake/点悬浮球──► LISTEN（8 s，说话则每次 +1.2 s，最长 16 s）
              │                                         │
              │                                         ├─ 命中命令说法 ─► CommandExecutor.execute(id)
              │                                         │        │
              │                                         │        ├─ risk=confirm（关机）─► CONFIRM 8 s（等「确认」）
              │                                         │        └─ 执行结果 → Beep.ok / Beep.err
              │                                         └─ 超时无声 ─► 回 IDLE
              └───────────────────────────────────────────────────────┘
```

- 唤醒成功时若屏幕熄灭：自动点亮（`screen.wake` 语义由服务实现）。
- 主界面可手动触发聆听；停止监听 / 取消由悬浮球或超时完成。

## 3. 模块地图（`plan-a-ondevice/src/com/local/dingvoice/`）

| 文件 | 职责 |
|---|---|
| `MainActivity.java` | 主界面：v2.3 首次安装引导卡（基础能力 4 项 + 完整能力 2 项，含 token 与广播示例）、状态行、指令表（由 `CommandRegistry` 动态生成） |
| `VoiceService.java` | 常驻前台服务：音频线程 + KWS 引擎 + 状态机（IDLE / LISTEN / CONFIRM），确认关机二次窗口 |
| `AudioSource.java` | 采集：16 kHz 单声道，TDM `deint` 自动检测（8/3），前级 `peakAgc(-12 dBFS, +32 dB, 4 s 释放)` |
| `KwsEngine.java` | sherpa-onnx KWS 封装（关键词表、阈值/权重、束搜索、结果回调） |
| `FloatingMic.java` | 悬浮球：点击直接进入 LISTEN / 取消 |
| `CommandRegistry.java` | 读取 `assets/commands.json` 单例（16 命令 / 53 词条），启动日志 `registry: 16 cmds / 53 phrases` |
| `CommandExecutor.java` | DSL 动作解释器：`execute(id)` / `executeLine(dsl)`，逐条执行、遇失败即停、返回 bool |
| `CmdReceiver.java` | 导出广播 `com.local.dingvoice.CMD`：token 校验、`id` / `line` / `status`、`risk≠safe` 需确认 |
| `Root.java` | Root 状态机 `UNKNOWN/DENIED/GRANTED`，`probe()` 触发授权弹窗，`execSync()` |
| `LockAdmin.java` | DeviceAdminReceiver：无 root 时 `lockNow()` 息屏降级 |
| `Caps.java` | 能力检测（录音 / 悬浮窗 / 写设置 / 电池白名单 / 设备管理器 / Root）与文案 |
| `Prefs.java` / `Logs.java` / `Beep.java` | 配置与随机 8 位 hex token / 环形日志 / 提示音（媒体流，跟随系统媒体音量） |
| `BootReceiver.java` | 开机自启 |
| `Probe.java` / `RateTest.java` / `Rec.java` | 诊断：权限探测、码率/语速测试、录音 |

## 4. 命令表（`assets/commands.json`，16 条 / 53 词条）

| 分类 | 命令 id | 动作（DSL） | 能力 | 风险 |
|---|---|---|---|---|
| 系统 | `shutdown` | `power.shutdown` | root | confirm（二次确认 `confirm_shutdown`） |
| 系统 | `screen_off` | `screen.off` | root \| admin | safe |
| 系统 | `home` | `home` | base | safe |
| 媒体 | `play_pause` / `next` / `prev` | `media.key …` | base | safe |
| 媒体 | `vol_up` / `vol_down` | `volume.delta music ±1` | base | safe |
| 媒体 | `mute` | `volume.set music 0` | base | safe |
| 显示 | `bright_up` / `bright_down` | `brightness.delta ±25` | perm:WRITE_SETTINGS | safe |
| 应用 | `open_settings` / `open_music` / `open_cast` / `open_tomato` | `app.launch <key>` | base | safe |

- 应用包映射：`settings→com.android.settings`，`music→github.paroj.dsub2000`，`cast→com.weenas.castbay`，`tomato→org.nsh07.pomodoro`。
- 新增说法/命令：改 `assets/commands.json` → `python m1_gen_keywords.py`（`sherpa-onnx-cli text2token ppinyin` 重新生成 `assets/keywords.txt`）→ `bash build.sh`。

## 5. 能力分级（端侧权限获取阶梯）

| 级别 | 需要 | 提供的能力 | 获取方式 |
|---|---|---|---|
| 基础 | 录音权限 | 唤醒、媒体控制、Home、应用启动 | 首次启动请求 |
| 增强 | 悬浮窗 | 悬浮球触发聆听 | 引导卡跳设置 |
| 增强 | 修改系统设置 | 亮度 ± | 引导卡跳设置 |
| 增强 | 电池白名单 | 长期常驻不被杀 | 引导卡 / root 自动加白 |
| 完整 | 设备管理器 | 无 root 时 `lockNow()` 息屏 | 引导卡激活设备管理器 |
| 完整 | Root | 关机/重启、息屏直下、按键兜底、shell | 引导卡「申请」触发 `su` 授权 |

## 6. 关键参数

| 参数 | 值 | 位置 |
|---|---|---|
| 采样率 | 16 kHz / 16-bit / 单声道 | `AudioSource.SAMPLE_RATE` |
| 前级 AGC | 目标 −12 dBFS、上限 +32 dB、释放 4 s（v2.3 自 −15/+22/2s 调整） | `AudioSource` |
| 唤醒词 | 「龙猫龙猫」 weight 4.0 / threshold 0.03 / 束宽 10 | `commands.json` `wake` + `KwsEngine` |
| 命令默认 | weight 1.6 / threshold 0.14 | `commands.json` `defaults` |
| LISTEN 窗口 | 初始 8 s；检测到说话延长至 16 s（每次 +1.2 s） | `VoiceService.LISTEN_*` |
| CONFIRM 窗口 | 8 s | `CommandExecutor.CONFIRM_WINDOW_MS` |
| 广播 action | `com.local.dingvoice.CMD`，Prefs `token`（随机 8 位 hex） | `CmdReceiver` |

## 7. 构建 / 安装 / 验证

```bash
cd plan-a-ondevice && bash build.sh          # 产出 app.apk（约 19.6 MB）；工具链默认取 .tools（可用 DV_TOOLS 覆盖）
adb -s SN-DEMO-0001 install -r plan-a-ondevice/app.apk
adb -s SN-DEMO-0001 shell "am start -n com.local.dingvoice/.MainActivity"
adb -s SN-DEMO-0001 logcat -v time -s DingVoice:V AndroidRuntime:E
# 广播自检（token 见主界面引导卡底部）
adb -s SN-DEMO-0001 shell "am broadcast -a com.local.dingvoice.CMD -n com.local.dingvoice/.CmdReceiver --es token <TOKEN> --ez status true"
```

当前交付物：`plan-a-ondevice/龙猫语音助手-v2.5.apk`（19,779,966 B，MD5 `71a7d6df944e9ded5f7622f50e433c07`，versionCode 16 / versionName 2.5）。

v2.4 反馈与延时要点：命令执行改后台线程 `executeAsync`（命中白闪 → >70 ms 补播极轻 `heard` 点按 → 完成播 ok/err + 绿/红闪环）；LISTEN 人声脉冲环；窗口超时补失败音；KWS 喂帧 100→50 ms（喂帧数组长度必须恰为 `FRAME`，见 `model_eval.md` §17），真机 `PERF avg=21.4ms/frame util=43%`。

v2.5 原厂借鉴落地（详见 `model_eval.md` §18、`original-voice-analysis.md` §6）：KWS 通道独立 +3 dB 增益；oneshot 1 s 预缓存 / 唤醒后回溯 500 ms（每帧最多补喂 2 帧防录音缓冲溢出）；4 s 沉默轻提示（`prompt` 音 + 琥珀环）；唤醒应答音 wake1/2/3 随机不重复；IDLE 态提示音播放期间屏蔽 KWS（`Beep.busy()`）；麦克风健康自检（`mic_silent`/`mic_clip` 日志 + 主界面状态行）。真机只读验证 `PERF avg=21.2ms/frame util=42%`、`MIC diag=ok`，无溢出；人声体验待用户实测。

## 8. 已知限制与演进方向

- 限制：词表固定（53 词条内）、不能理解自由长句；单设备；无 Gradle / CI；targetSdk 27；仅打 `armeabi-v7a`；真机验证日志由只读 logcat 采集（不入库）。
- 已提出、未拍板的 A 方向：`ControlServer`（局域网 HTTP 8765）、`AlarmManager` 定时触发、自定义说法热加载（`files/custom_keywords.txt`）、LISTEN 窗口内流式 ASR 槽位。
- 小修待办：`MainActivity` 的 `onCreate` 与 `onResume` 在 Root 状态未回时各触发一次 `probeRoot(false)`（无害，可加防重入标记）。
