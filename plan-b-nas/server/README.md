# plan-b-nas/server —— NAS 服务端（b0.4：协议核心 + 真实模型 + 体验优化 v1 + 通信加固 + L1 设备管理页 + 原厂借鉴协议扩展）

职责：接收叮当端上行的 PCM 音频，做**流式 ASR + 可选两遍识别 + 规则 NLU**，把「命令 id + DSL 动作列表」下发给端侧执行；**无 LLM / 知识问答**。运行环境：局域网 x86_64 NAS，Docker Compose，纯 CPU。

> 核心（`protocol/net/session/nlu/vad/config`）**只用 Python 标准库**；`sherpa-onnx` + `numpy` 仅在 `asr.kind=sherpa` 时加载；`asr.kind=mock` 不需要任何模型即可跑通全链路与全部测试。

## 状态（2026-12-30）

| 模块 | 状态 |
|---|---|
| 协议 v1 接入：帧编解码、hello/token、2 s 心跳、6 s 判死、5 s hello 超时、`bad_state`（≤3 次）、`err` 码 | ✅ 已实现（`app/protocol.py`、`app/net.py`），集成测试覆盖 |
| 会话状态机：单活动会话、`wake` 顶替旧会话、20 s 上限、端点 / `end` 冲刷、`cancel` 丢弃、结论后忽略音频、奇数/超长 PCM 丢弃 | ✅ 已实现（`app/session.py`） |
| 能量端点 VAD（`speech_db=-40` / `min_speech_ms=120` / `silence_ms=300`；v2 优化新增 `early_enabled=true` / `early_silence_ms=160` 自适应提前端点） | ✅ 已实现（`app/vad.py`），参数可配，待在真机语料上标定 |
| 流式 ASR：`mock`（逐字吐字，链路测试用）/ `sherpa`（OnlineRecognizer.from_transducer，int8） | ✅ **已用真实模型（streaming-zipformer int8）端到端验证**；NAS Docker 内实测待做 |
| 两遍识别：端点先发 `partial{ep:true}`（先于重识别下发）供端侧即时反馈 → 离线模型（SenseVoice-small / Paraformer，`num_threads=4`）对整段重识别出 `final`；失败/为空回退第一遍 | ✅ 真实模型验证通过（`sim_client --wav` 端到端 `partial{sp}` → `partial{ep}` → `final`；64 条基准见 `BENCH.md`） |
| 规则 NLU：`commands.json`（21 条命令 / 225 说法 / 7 槽位正则）→ 归一化 → 槽位模式 + 参数钳制 → 精确 → 包含（≥3 字、最长唯一）→ 同音/近音兜底（pypinyin，0.83–0.93，歧义放弃，`match="homophone"`）→ 模糊（≥4 字、编辑距离 ≤1）→ `nomatch` | ✅ 已实现（`app/nlu.py`），单测 19 项 |
| 通信稳定性（b0.3）：写后带超时 drain / 背压、`SO_KEEPALIVE`、突发让出、半开 6 s 判死、RST 清理、cancel/新 wake 丢弃在途结论 | ✅ 已实现并压测（`tests/net_stability.py` 6/6；真实模型服务端同 6/6） |
| 响应及时性（b0.3）：结论两阶段——端点帧先 flush `partial{ep}`，`finish` + 第二遍重识别 + NLU 丢线程池（`asyncio.to_thread`） | ✅ 已实现（`app/session.py`、`app/net.py`）；真实模型 ep→final 179–295 ms（改前 15 ms） |
| L1 设备管理页（b0.3）：注册表 `data/devices.json` + HTTP `:8767`（`X-Admin-Password`）+ 单页 UI；列表/在线/最近结果/活动日志、添加/重命名/禁用/启用/轮换 token/删除，热生效并踢下线 | ✅ 已实现（`app/admin.py`），测试 3 项；`config.json` 已启用（口令见该文件） |
| 原厂借鉴协议扩展（b0.4）：`wake.ww` oneshot 唤醒词段裁剪（前 `end-start` 采样丢弃，上限 10 s）、`wake.interrupt` / `wake.src=tap/key` 日志、`partial{wake:true}` 唤醒预反馈（收到 wake 立即回并 flush）、`hello`/`ping` 可选 `diag` 诊断上报（6 字段白名单，管理页设备行显示） | ✅ 已实现（`app/session.py`、`app/net.py`、`app/admin.py`）；真实模型 oneshot「龙猫龙猫+回桌面」裁剪后 `match=exact score=1.0`（不裁剪仅 `contains 0.429`），见 `BENCH.md` §6 |
| HTTP `GET /health` | ✅ 已实现（8766，b0.3 起多一个 `admin` 布尔字段） |
| JSONL 日志（`data/logs/YYYY-MM-DD.jsonl`）与 `save_audio`（wav 落盘，默认关） | ✅ 已实现 |
| Dockerfile / docker-compose.yml / requirements.txt | ✅ 已写（本机无 Docker，未实测 build；NAS 上首次 `docker compose up -d --build` 时验证） |

测试现状：`tests/test_nlu.py` 19 项 + `tests/test_protocol.py` 41 项 = **60 项全过**（含 `partial{sp}`、自适应提前端点、4 项响应/在途结论专项、3 项管理页专项、4 项 b0.4 专项：`partial{wake:true}`+ww 裁剪、ww 非法/interrupt 日志、ww 上限、diag 上报与白名单）；`tests/net_stability.py` **6/6**（进程内 mock 与真实模型服务端均通过）；`tests/sim_client.py` 模拟设备联调通过；`tests/soak_heartbeat.py` 回环 12 s / 24 次 ping：P50 0.58 ms、P95 1.11 ms、丢包 0、断流 0。

体验优化 v1（2026-12-30，详见 **`BENCH.md`**）：① NLU 同音/近音兜底——64 条真实模型基准两遍命中 **53/64 → 62/64（82.8% → 96.9%）**，同音兜底命中 12 条；② 反馈分层——新增 `partial{sp:true}`（开口即发）、`partial{ep:true}` 先于重识别下发；③ 延时——SenseVoice `num_threads=4`（重识别 P50 146 → 126 ms）、自适应提前端点（尾静音 ≥160 ms 且流式文本已是精确唯一命令时提前收尾，实测收益小、保留默认开启）、`lat.total=ep+asr+nlu`。

真实模型现状（2026-12-30 本机实测；b0.4 复测 `sim_client --wav`）：`hello_ok.server=b0.4`，`home` 单独回放 `final` cmd=home exact score=1.0（ep→final 349 ms）；oneshot「龙猫龙猫+回桌面」拼接 wav（`--ww-ms 1134`）→ `partial{wake:true}` 33 ms 即到、裁剪后 `text="回桌面。"` exact 1.0（ep→final 234 ms），不裁剪时 `text="龙猫龙猫回桌面。"` 仅 `contains 0.429`。管理页 overview 已能显示 `diag`（`mic_rms_db/kws_avg_ms` 等）。`models/` 已放 `streaming-zipformer`（bilingual zh-en 2023-02-20 int8，首遍）与 `sense-voice`（SenseVoice-small int8，第二遍）；`config.json`（`asr.kind=sherpa`、`asr.rescore.enabled=true`、`rescore.num_threads=4`、`vad.early_enabled=true`、`nlu.homophone=true`）下 `sim_client.py --wav <16k wav>` 端到端通过：`partial{"text":"","sp":true}` → partial → `partial{ep:true}` → `final`，`lat={ep:320,asr:150,nlu:0,total:470}`（`asr` 已从 190–220 ms 降至 ~150 ms 量级，见 `BENCH.md`）。b0.3 起重识别移入线程池：真实模型回放 `home` 时 `partial{ep}` 先到、179 ms 后 `final`（改前仅差 15 ms，ep 被重识别堵住）；2 路并发实时会话期间心跳 ping 23 次 P50 1 ms / max 67 ms。**`config.json` 的 `devices[].token` / 注册表里 `SN-DEMO-0001` 的 token 仍是示例值 `0123456789abcdef`，接真机前须改为端侧一致的 token（可先在管理页轮换）。**

## 目录

```
server/
├── Dockerfile / docker-compose.yml / requirements.txt / .dockerignore
├── config.example.json           # 复制为 config.json 后填 devices[].sn / token
├── commands.json                 # B 权威命令表（独立 schema：patterns 槽位 / params / say / actions / apps）
├── app/
│   ├── main.py                   # 入口：读配置 → NLU + 识别器 → Server；--port/--asr/--mock-text/--admin-host/--admin-port 等覆盖
│   ├── config.py                 # JSON 配置加载、默认值合并、相对路径解析（按配置文件所在目录）
│   ├── protocol.py               # 帧编解码（4B 长度 + 1B 类型 + payload）与常量、测试音生成
│   ├── net.py                    # asyncio TCP：鉴权、心跳、会话分发、端点 flush + 线程池结论、带超时 drain、踢下线、/health、JSONL 日志
│   ├── admin.py                  # L1 设备管理：注册表 DeviceRegistry + 管理 HTTP（:8767）+ 单页管理界面（内嵌 HTML/JS）
│   ├── session.py                # 会话状态机：feed_pcm（端点即返回 partial{ep}）/ begin_end / build_final（线程里跑重活）
│   ├── vad.py                    # 能量端点（dBFS RMS）
│   ├── asr.py                    # MockRecognizer / SherpaStreamingRecognizer / SherpaOfflineRescorer / build_recognizer
│   ├── nlu.py                    # 归一化、中文数字解析、血缘/包含/模糊匹配、参数校验与钳制
│   └── tts.py                    # P4 预留（当前不启用；决策 D11 不做语音回复）
├── BENCH.md                      # 基准：v1 准确率/时延 + v2 通信稳定性与响应及时性（§5）
├── models/                       # 挂载模型（不进镜像）；见 models/README.md
├── data/                         # devices.json 注册表、logs/*.jsonl、audio/（运行时生成）
└── tests/
    ├── test_nlu.py               # NLU 单测（表内 21 条命令 + 负样本 + 参数/歧义/校验）
    ├── test_protocol.py          # 协议与服务端集成测试（真 asyncio 服务 + mock ASR）
    ├── sim_client.py             # 模拟叮当端：hello→wake→PCM→final/ack/end（支持 wav / 测试音 / 实时节奏；--ww-ms oneshot 裁剪、--interrupt；打印 ep→final 间隔）
    ├── net_stability.py          # 稳定性/响应压测：心跳 RTT、半开、RST、重连风暴、错误隔离、并发会话下 ping
    └── soak_heartbeat.py         # 心跳 soak + RTT 统计（P0 验收阈值 P50≤30ms / P95≤100ms / 0 断流）
```

## 运行

### 本机（Windows / 任意有 Python 3.11+ 的机器）

```bash
cd plan-b-nas/server
cp config.example.json config.json          # 填 devices[].sn / token（token 为 16 位 hex，与端侧一致）与 admin.password（非空才启动管理页）
python -m app.main --config config.json     # 默认 0.0.0.0:8765，health :8766，管理页 :8767；--host 127.0.0.1 仅本机
curl -s http://127.0.0.1:8766/health
# 浏览器打开 http://<nas-ip>:8767/ ，输入自己填的 admin.password（非空才启动管理页）
```

Windows 上若没有全局 python，也可用 A 的 venv：
`../../plan-a-ondevice/.venv/Scripts/python.exe -m app.main --config config.json`

常用覆盖：`--port 8765 --health-port 8766 --admin-host 127.0.0.1 --admin-port 8767 --asr mock|sherpa --mock-text 息屏 --speech-db -40 --silence-ms 300 --max-session-s 20 --log-level DEBUG`。

**设备注册表**：启用 admin 后首次启动会把 `config.json` 的 `devices[]` 导入 `data/devices.json`；之后白名单以注册表为准（管理页新增/禁用/轮换即时生效并持久化）。`admin.password` 为空时管理页不监听，`data/devices.json` 仍生效。

### NAS（Docker Compose，x86_64）

```bash
cd plan-b-nas/server
cp config.example.json config.json          # 填 SN/token；默认 asr.kind=mock 先跑通链路
docker compose up -d --build
docker compose logs -f --tail=50
curl -s http://<nas-ip>:8766/health
```

接真实模型：把模型放进 `models/`（见 `models/README.md`），`config.json` 改 `asr.kind=sherpa`、`asr.model_dir`、按需 `asr.rescore.enabled=true`，然后 `docker compose restart`。

**已打好的安装包**：Docker 离线镜像 `../dist/dingvoice-nas_0.4.0_docker.tar.gz`（`docker load -i` 后用上面的 compose/`docker run`）；fnOS 一键包 `../dist-fpk/dingvoice-nas_0.4.0_x86.fpk`（内置镜像 + 模型 + 随机管理口令初始化）。构建方式、运行期路径、排障与真机验证清单见 `../packaging/fnos/README.md`。

## 自测

```bash
# 全部单测 / 集成测试（60 项）
python -m unittest discover -s tests -v

# 通信稳定性 / 响应及时性压测（进程内 mock；--external 打运行中的服务端）
python tests/net_stability.py
python tests/net_stability.py --external --port 8765 --health-port 8766 --token 0123456789abcdef

# 模拟设备（另起一个终端先启动服务端）
python tests/sim_client.py --token 0123456789abcdef                 # 0.6s 测试音 + 0.4s 静音 → final screen_off
python tests/sim_client.py --token 0123456789abcdef --tone 0 --tail 0.6   # 纯静音 → nomatch(no_speech)
python tests/sim_client.py --token 0123456789abcdef --wav rec.wav --realtime --repeat 3 --ack   # 真实录音，实时节奏
python tests/sim_client.py --token 0123456789abcdef --no-end --end-reason cancel                 # 取消场景
python tests/sim_client.py --token 0123456789abcdef --wav wake+home.wav --ww-ms 1134 --realtime --ack   # b0.4 oneshot：流开头 1134 ms 为唤醒词，服务端裁掉
python tests/sim_client.py --token 0123456789abcdef --src tap --interrupt --realtime --ack          # b0.4：src=tap / interrupt=true

# 两遍识别基准（真实模型，64 条 TTS 噪声语料；--no-homophone / --no-rescore / --no-early 消融）
python tests/bench_two_pass.py --wavs "../../plan-a-ondevice/m0_audio/tts_noise10/*__p0.wav"

# 心跳 / RTT soak（P0 验收 1800 s；局域网内对 NAS 跑）
python tests/soak_heartbeat.py --host <nas-ip> --token 0123456789abcdef --seconds 1800
```

## 关键设计（与协议 / 方案文档对应）

| 项 | 实现 |
|---|---|
| 鉴权 | `hello.token` 常量时间比较（`hmac.compare_digest`），按 `devices[].sn` 白名单；失败 `err bad_token` 并断开、记来源 IP |
| 心跳 | 服务端每 `hb_s`（2 s）无下行即发 `ping{ts}`；任何入帧刷新 `last_rx`；`rx_timeout_s`（6 s）无帧判死 |
| 会话 | 每连接一个活动会话；`wake{sid}` 顶替未结束会话；音频帧仅在会话内有效；20 s 上限由看门狗 0.2 s 粒度检查 |
| 端点与反馈 | 端点帧**先写并 flush** `partial{sid,text,ep:true}`（端侧「听到了」提示音的依据），随后在**线程池**做 `finish` + 第二遍识别 + NLU，再发 `final`/`nomatch`；期间事件循环不被阻塞 |
| 稳定性（b0.3） | 所有下行后带超时 `drain`（`drain_timeout_s=5`，超时记 `slow_client` 并断开）；`SO_KEEPALIVE`；每帧后 `sleep(0)` 让出；`cancel`/新 `wake` 取消在途结论；`net_stability.py` 压测 6/6 |
| 原厂借鉴（b0.4） | `wake.ww{start,end}`：`Session(wake_trim=end-start)` 在 `feed_pcm` 最前按采样丢弃唤醒词段（不进 VAD/流式 ASR/两遍缓存/`audio_ms`，跨帧边界安全）；`wake` 合法即回 `partial{sid,wake:true}` 并 `drain`；`_sanitize_diag` 只收 `mic_rms_db/mic_peak_db/dropped/clips/kws_avg_ms/kws_util_pct` 六个数值键，存 `dev_meta.diag/diag_ts`，overview 下发、管理页设备行渲染 |
| 管理页（b0.3） | `GET /`（页面）、`/api/overview`、`/api/activity`、`POST /api/devices`、`POST /api/devices/<sn>/{rename,token,enable,disable}`、`DELETE /api/devices/<sn>`；均需 `X-Admin-Password`；新增/禁用/启用/轮换/删除后热重建白名单并踢在线连接（`err disabled` / `err bad_token`） |
| 两遍识别 | 流式器出 partial / 第一遍文本；`rescore(pcm)` 对会话整段（≤20 s）重识别；结果非空则覆盖；`lat.asr` 记第二遍耗时 |
| NLU | 归一化：NFKC + 小写 + 只保留 `[0-9a-z%]` 与汉字；中文数字在槽位解析时转换（含「一半」→50）；槽位越界按 `clamp` 钳制；`say` 条目可为 `{"text","actions"}` 覆盖动作（用于「很多 → 3/50」等档位） |
| 日志 | `data/logs/YYYY-MM-DD.jsonl`：`server_start/hello/session_start/session_replaced/result/session_end/session_abort/ack/bad_state/err/pcm_drop/close/slow_client/admin/admin_kick/server_stop` 等事件；`result` 含 `text/cmd/dsl/risk/match/score/reason/lat{ep,asr,nlu}/audio_ms/peak_db/two_pass/rescore_used` |

## 已知限制 / 待办（P1 真机前）

1. **NAS Docker 内尚未实测真实模型**：本机 Windows（Z 盘 venv）已用真实 `streaming-zipformer` + `sense-voice` 端到端验证；NAS 上首次 `docker compose up` 需确认模型挂载路径、sherpa-onnx wheel 与 4 线程表现（预期与本机同量级）。
2. **VAD 为固定能量阈值**：未做噪声自适应，需用叮当真机远场录音标定 `speech_db` / `silence_ms`；必要时换 Silero/TEN-VAD（接口不变）。
3. **流式解码仍在事件循环、重识别已线程化**：`stream.feed` 每帧 ~5 ms（40 ms 一帧），`rescore` 已进线程池；2–3 台不同时唤醒的接入管理已够用（外部压测 2 路并发会话 + 第 3 路心跳通过，ping max 67 ms）。若将来多台同时长句说话，再把 `feed` 移入线程池并按会话排队。
   - 提前端点依赖流式解码在 160 ms 尾静音内已成词，实测 zipformer 解码滞后使多数样本仍走 300 ms 端点；收益有限但不回退（可由 `vad.early_enabled=false` 关闭）。
5. `commands.json` 热加载未做（改完重启进程即可，端侧无需重装）。
6. 32 位 / ARM NAS 无官方 sherpa-onnx wheel，需要 x86_64（决策 D1）。
