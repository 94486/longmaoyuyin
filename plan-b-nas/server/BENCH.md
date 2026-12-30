# 方案 B 语音体验优化基准（v1：准确率 / 反馈 / 延时）

时间：2026-12-30（本机 Windows，Python 3.13，sherpa-onnx 2.0.4，CPU）

## 1. 改动摘要

| 方向 | 改动 |
|---|---|
| 准确率 | NLU 新增 **同音/近音兜底**（`app/nlu.py`，依赖 `pypinyin`，无该库自动关闭）：去句尾语气词后按无声调拼音逐字匹配，完全同音 0.93 / 同音不同调 0.90；3 字及以上同声调且音节拼音编辑距离合计 ≤2 的近音 0.86/0.83；跨命令并列判歧义放弃。`match="homophone"` |
| 反馈 | 新增 `partial{sp:true}`（开口即发，端侧给轻量「在听」反馈）；`partial{ep:true}` 改为**先于** `finish()`/第二遍识别立即下发（端侧「已说完、处理中」）；协议文档新增反馈分层表 |
| 延时 | ① 自适应提前端点：尾静音 ≥160 ms 且流式文本已是「精确唯一、非更长说法前缀」的命令说法时立即收尾（默认 300 ms → 约 140 ms）；`vad.early_enabled / early_silence_ms` 可调；② 第二遍 SenseVoice `num_threads=4`（154 → 126 ms）；③ `lat.total = ep+asr+nlu` 便于端到端观测 |

## 2. 准确率（真实模型两遍识别，`tests/bench_two_pass.py`）

语料：A 的 `m0_audio/tts_noise10/*__p0.wav`（标称电平、10 dB 噪声），16 个命令 id × 4 音色 = 64 条（`wake` 跳过，其中 sample 内的 2 个 TTS 样本本身存在 ASR 同音误差）。

| 指标 | 优化前（无同音兜底） | 优化后 |
|---|---|---|
| 第一遍流式 NLU 命中 | 34/64（53.1%） | 35/64（54.7%） |
| 第二遍 SenseVoice 后 NLU 命中 | **53/64（82.8%）** | **62/64（96.9%）** |
| 由同音兜底命中的条数 | 0 | 12 |
| 剩余未命中 | 11 条（西平×4、因两家、番茄食重、爱一点、音量解/因谅解/经谅解、上一上） | 2 条：`上一上`（非近音）、`经谅解`（与 音量加/音量减 并列歧义，主动放弃） |

- 说明：`bench_two_pass.py --no-homophone` 为优化前基线；`--no-early` 关闭提前端点估算。
- 短词保守策略：2 字只认完全同音（防止「音量解」在音量加/减之间误配）；3 字及以上才允许同声调近音。

## 3. 估计时延（说完话 → final，ms）

| 项 | 优化前 | 优化后 |
|---|---|---|
| 尾静音等待 `ep` | 300（固定） | 160（9/64 条流式文本已精确成词，提前收尾）；其余 300 |
| 第二遍重识别 `asr`（P50 / P95） | 146 / 176（2 线程） | 126 / —（4 线程，24 条样本实测 126 vs 154 vs 237 ms for 4/2/1 线程） |
| 合计 P50 / P95（估计） | 446 / 476 | 440 / 474（均值 ep 300→280） |

无法继续压缩的部分（尾静音 + 第二遍）由 **sp → ep → final 三段反馈**填充：开口即「在听」、说完即「处理中」、出结果即成功/失败/未听懂音，端侧感知等待从「无回应的 ~450 ms」变为「每段都有回应」。

**提前端点实测修正**：`bench_two_pass.py` 的 `early_end`（9/64）用「finish 后的第一遍文本」估算，是上界；实际服务端在尾静音 160 ms 时读取的是**当时**的流式文本，zipformer 输出有解码滞后，`--realtime` 回放 3 条（打开音乐 / 静音 / 回桌面）均未触发（`lat.ep=320`）。该机制安全但收益有限，保留默认开启（流式输出早于 300 ms 成词时可省 140 ms），不把它计入主要收益；主要收益来自：同音兜底（+14.1 个百分点）、4 线程重识别（P50 146→126 ms）、sp/ep 反馈分层。

## 4. 复现

```bash
cd plan-b-nas/server
PY=python
"$PY" tests/bench_two_pass.py --wavs "../../plan-a-ondevice/m0_audio/tts_noise10/*__p0.wav"
"$PY" tests/bench_two_pass.py --wavs ".../*__p0.wav" --no-homophone --no-early
"$PY" -m unittest discover -s tests        # 49 项
```


## 5. 通信稳定性与服务端响应及时性（v2 / b0.3）

### 5.1 改前问题（实测）

- **ep 反馈被重识别堵住**：`feed_pcm` 在端点帧内同步调用 `finish + rescore + NLU`，`partial{ep}` 与 `final` 在同一回调里一起写出。真实模型回放 `home`（`sim_client --realtime`）：`partial{ep}` @2.236 s、`final` @2.251 s，**只差 15 ms**，而 `lat.asr=128 ms` → 端侧的「已说完」提示实际要等重识别结束才收到。
- **重识别期间事件循环被占**：`rescore` 同步跑在事件循环线程（90–190 ms），期间同连接 `pong`、其他设备的心跳与帧处理全部排队。
- **无写背压保护**：`send_json` 只 `write` 不 `drain`，半开 / 卡死客户端会让写缓冲无限增长；看门狗里的 `drain` 没有超时。

### 5.2 改动

| 方向 | 改动 |
|---|---|
| 结论两阶段 | `session.py`：端点帧只做 `begin_endpoint()` → 立即返回 `partial{ep}`；`build_final()` 负责 `finish + rescore + NLU`。`net.py`：先 `_emit`（写 + drain）端点帧，再把 `build_final` 丢 `asyncio.to_thread`，结束后下发 `final/nomatch`。`end` / 20 s 上限同样走线程；`cancel` 或新 `wake` 取消在途任务、旧结论作废 |
| 事件循环公平 | 每帧处理完 `await asyncio.sleep(0)`；`SO_KEEPALIVE` |
| 写背压 | 所有下行消息后带超时 `drain`（`server.drain_timeout_s=5`）：超时记 `slow_client` 并断开；看门狗用同一带超时 drain |
| 端侧规范 | 协议 §3.1 明确 B App 必须实现的传输层规则（独立读循环、自动回 pong、2 s ping / 6 s 判死、退避 1→2→4→8 s ±20%、drain 2 s、积压 1.5 s 丢弃、`err{bad_token|disabled}` 停快速重连） |

### 5.3 实测（真实模型，`config.json`，本机）

| 指标 | 改前 | 改后 |
|---|---|---|
| 回放 `home`：`partial{ep}` → `final` 到达间隔 | 15 ms（ep 被扣到重识别结束才发） | **179 ms**（`lat.asr=151 ms`）；`mute` 实测 295 ms（`lat.asr=189 ms`） |
| 重识别进行中 ping RTT | 被阻塞 ≥ rescore 时长（≈100–200 ms） | 单测（350 ms 慢 rescore）`pong` < 120 ms 返回；真实服务端 2 路并发会话期间 ping 23 次 P50=1 ms、max=67 ms（`net_stability.py --external`） |
| 专项单测 | — | `test_ep_partial_flushed_before_slow_rescore`（ep 至少早于 final 180 ms）、`test_pong_responsive_while_rescore_running`、`test_cancel_discards_pending_final`、`test_new_wake_discards_pending_final_of_old_sid` |

### 5.4 通信稳定性压测（`tests/net_stability.py`）

本机进程内 mock 服务端（`hb_s=0.3 / rx_timeout_s=1.2 / drain_timeout_s=0.5`）：

| 场景 | 结果 |
|---|---|
| 心跳 RTT（10 次） | P50 0.5 ms / P95 1.6 ms |
| 半开连接（hello 后不再发帧） | 1.23 s 被服务端断开（= rx_timeout） |
| 会话中 RST ×4 | `connected=0 sessions=0`，无残留 |
| 重连风暴（20 串行 + 8 并发） | 28 次握手全成功，`connected=0` |
| 错误隔离（错 token / 坏长度 / 坏 JSON / 奇数 PCM / 未知帧 / 未知 t） | 全部按预期拒绝或容忍，正常连接 ping 正常 |
| 2 路并发会话（慢重识别 250 ms 放大）+ 第 3 路 ping | 两路均出 `final`；重识别期间 ping 26 次 P50 0 ms / max 1 ms |

真实模型服务端（`--external`，`hb_s=2 / rx_timeout_s=6`）：**6/6 通过**；心跳 P50 0.8 ms / P95 19.6 ms；半开 6.15 s 断开；RST / 重连风暴 / 错误隔离均通过；2 路并发实时会话均出 `final`，期间 ping 23 次 P50 1 ms / max 67 ms。

### 5.5 L1 设备管理页（b0.3）

- `data/devices.json` 注册表（`sn / name / token / enabled / created_at`），首次由 `config.json` 的 `devices[]` 导入，之后以注册表为准。
- 管理页 `http://<nas-ip>:8767/`：`admin.password` 非空才监听；接口需 `X-Admin-Password`（常量时间比较）；页面/接口只面向局域网。
- 能力：服务概况（在线设备/会话/心跳参数/运行时长/ASR）、设备表（在线状态、IP、app 版本、最近结果与 `lat`、最近在线）、最近活动（读当天 JSONL 尾部）；添加设备（生成 16 位 token 一次性显示）、重命名、禁用/启用、轮换 token、删除。
- 热生效：新增/禁用/启用/轮换/删除立即重建白名单并踢掉在线连接（`err disabled` / `err bad_token`），持久化到注册表；被禁用设备重连回 `err disabled`。管理操作写 JSONL（`admin` / `admin_kick`）。
- 测试：`TestAdmin` 3 项（鉴权与概况、设备全生命周期、注册表导入与禁用持久化）。

### 5.6 多设备（2–3 台）说明

- 每连接独立 `Conn` / 会话 / 心跳 / 看门狗；重识别在线程池并发（SenseVoice 每次 ~100–190 ms，4 线程）；流式解码仍在事件循环（zipformer 每帧 ~5 ms，40 ms 一帧）。
- 不同时唤醒时 2–3 台完全够用（真实模型 2 路并发实时会话 + 第 3 路心跳压测通过）；若将来多台同时长句说话，再把 `stream.feed` 也放进线程池并按会话排队。

### 5.7 复现

```bash
cd plan-b-nas/server
PY=python
"$PY" -m unittest discover -s tests            # 60 项（含 4 项响应/在途结论专项 + 3 项管理页 + 4 项 b0.4）
"$PY" tests/net_stability.py                   # 进程内 mock（6 项）
"$PY" tests/net_stability.py --external --port 8765 --health-port 8766   # 对运行中的服务端
"$PY" tests/sim_client.py --wav "../../plan-a-ondevice/m0_audio/tts_noise10/home__zh-CN-XiaoxiaoNeural__p0.wav" --tail 0.6 --realtime --ack
```

## 6. 原厂借鉴落地（b0.4：oneshot 裁剪 / 唤醒预反馈 / 诊断上报）

来源：`docs/original-voice-analysis.md`（原厂 TVS 协议 `RecognizerStarted{WakeWordIndices, initiator}`、两级唤醒反馈 `feedbackMaybeKeyWord → feedbackKeyword`、前端诊断码 `AI_VP_SYS_*`）§4.2；落地对照见该文 §6。全部为向后兼容追加（`proto` 仍为 1，旧端忽略新字段即可）。

### 6.1 改动

| 项 | 协议/实现 | 说明 |
|---|---|---|
| oneshot 唤醒词段裁剪 | `wake` 可选 `ww:{start,end}`（16 kHz 采样索引，相对流首样本）；`Session(wake_trim=end-start)` 在 `feed_pcm` 最前丢弃前 `(end-start)` 个采样；上限 10 s（`MAX_WAKE_TRIM_SAMPLES=160000`）；非法 `ww` 忽略不报错 | 丢弃的采样不进 VAD、流式 ASR、两遍缓存，也不计 `audio_ms`；跨 40 ms 帧边界安全（按采样裁，残余留到下一帧） |
| 唤醒预反馈 | 服务端收到合法 `wake` 立即 `send_json(partial{sid,wake:true})` + `drain` | 端侧可白闪/预亮「会话已建立」，不必等 `sp`；该帧无 `text` 字段 |
| `src` / `interrupt` | `wake.src` 取值 `kws`/`tap`/`key`；`wake.interrupt` bool | 仅写入 `session_start` 日志（`src/interrupt/ww/trim_samples`），不改变识别行为 |
| 端侧诊断上报 | `hello` / `ping` 可选 `diag{mic_rms_db, mic_peak_db, dropped, clips, kws_avg_ms, kws_util_pct}` | 白名单过滤（非数值/bool/NaN/未知键丢弃，保留 1 位小数），存 `dev_meta.diag/diag_ts`，`/api/overview` 下发，管理页设备行显示（`mic -47 dB · kws 21.4 ms`） |

### 6.2 真实模型实测（本机，`sim_client.py --realtime --ack`，b0.4 服务端）

输入：`home__zh-CN-XiaoxiaoNeural__p0.wav`（16k，1464 ms）与「`wake_set/wake__zh-CN-XiaoxiaoNeural__p0.wav`（重采样 16k、去首尾静音 934 ms）+ 200 ms 静音 + home」拼接（总 2598 ms，`--ww-ms 1134` 对应 `ww={start:0,end:18144}`）。

| 场景 | 首条下行 | 流式文本 | `final.text` | `match / score` | `lat`（ep/asr/total） | ep→final |
|---|---|---|---|---|---|---|
| home 单独 | `partial{wake:true}` @0.10 s | 回桌面 → 回桌面灭 | 回桌面。 | exact / 1.0 | 320 / 287 / 607 ms | 349 ms |
| oneshot + `ww` 裁剪 | `partial{wake:true}` @0.03 s | （裁剪后 1.47 s 才 `sp`）回桌面 → 回桌面灭 | 回桌面。 | **exact / 1.0** | 320 / 192 / 512 ms | 234 ms |
| oneshot 不裁剪 | 无 wake 预反馈（旧行为） | 龙猫猫龙龙… → 龙猫龙猫回桌面面 | 龙猫龙猫回桌面。 | **contains / 0.429** | 320 / 285 / 605 ms | 356 ms |

结论：裁剪掉唤醒词段后 ASR 文本干净（不含「龙猫龙猫」），从 `contains 0.429` 提升为 `exact 1.0`，且 `sp`/端点/`asr` 耗时不受影响；`session_start` 日志记录 `ww={'start':0,'end':18144}`、`trim_samples=18144`。`hello/ping` 带 `diag` 后 `/api/overview` 设备项返回 `diag={'mic_rms_db': -47.0, 'kws_avg_ms': 21.4}` 与 `diag_ts`。

### 6.3 测试

- `tests/test_protocol.py` 新增 4 项：`test_wake_partial_prefeedback_and_oneshot_trim`（wake 预反馈 + 500 ms 唤醒词段跨 13 帧裁剪后 `audio_ms=920`）、`test_wake_ww_invalid_and_src_interrupt_logged`（ww 非法不裁剪、`src=tap`/`interrupt=true` 入日志）、`test_wake_ww_trim_cap`（>10 s 截到 160000 采样；字符串 ww 忽略）、`test_diag_from_hello_and_ping_in_overview`（白名单过滤 + 管理页 overview）。
- 全套 **60 项全过**（nlu 19 + protocol 41）；`net_stability.py` 进程内 mock **6/6**（b0.4 复跑：心跳 P50 0.4 ms、半开 1.22 s 断开、4×RST 清理、28 次重连全成、错误隔离、2 路并发会话期间 ping max 2 ms）。
- 注意：`tests/test_nlu.py` 的同音用例依赖 `pypinyin`，系统 Python 未装时用 `plan-a-ondevice/.venv/Scripts/python.exe` 运行（或 `pip install pypinyin`）。

### 6.4 复现

```bash
cd plan-b-nas/server
PY=python
"$PY" -m unittest discover -s tests            # 60 项
"$PY" tests/net_stability.py                   # 6/6（进程内 mock）
"$PY" tests/sim_client.py --port 8765 --wav <home.wav> --tail 0.6 --realtime --ack
"$PY" tests/sim_client.py --port 8765 --wav <wake+home 拼接.wav> --ww-ms 1134 --tail 0.6 --realtime --ack
"$PY" tests/sim_client.py --port 8765 --wav <home.wav> --src tap --interrupt --realtime --ack
```
