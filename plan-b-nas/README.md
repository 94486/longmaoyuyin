# plan-b-nas —— 方案 B：NAS 识别 + 端侧执行

> 与 `plan-a-ondevice/` **互相独立**的第二方案：独立 APK（`com.local.dingvoice.nas`，「龙猫语音助手 · NAS 版」）、独立签名、独立 NAS 服务端；不与 A 共用 APK，可与 A 同机并存。
> 方案说明：`../docs/scheme-b-nas.md`；协议规范：`protocol/protocol-v1.md`。

## 当前状态（b0.4，2026-12-30）

| 项 | 状态 |
|---|---|
| 方案说明书 `docs/scheme-b-nas.md` | 完成（D1–D11 已定：x86 NAS / 2.4G / 无 LLM / 端侧唤醒「龙猫龙猫」/ 独立 App / 指令集沿用草案 / 两遍识别 + 端侧先反馈 / 不做 TTS） |
| 协议 `protocol/protocol-v1.md` | 完成（v1；b0.1 补充 `partial.ep`、`nomatch.lat`、`hello_ok.two_pass`；b0.2 补充 `partial.sp`、`partial.ep` 先于重识别、`lat.total`、`match="homophone"` 与「反馈分层」表；b0.3 新增 §3.1 传输层稳定性规则、`err disabled` 与管理面说明；b0.4 新增 §3.2 唤醒预反馈/oneshot/诊断上报、`wake.ww`/`interrupt`/`src=key`、`partial{wake:true}`、`hello|ping.diag`） |
| `server/` NAS 服务端 | **b0.4：协议核心 + 真实模型验证 + 优化 v1 + 通信加固 + L1 管理页 + 原厂借鉴协议扩展**：协议接入、会话、两遍识别、NLU 同音兜底、health、JSONL、Docker；**结论两阶段**（端点 `partial{ep}` 先 flush，重识别进线程池）；带超时 drain / 背压、半开 6 s 判死；`net_stability.py` 6/6；**L1 设备管理页**（`:8767` 口令鉴权 + `data/devices.json` 注册表，增删改/禁用/轮换 token 热生效并踢下线，2–3 台接入管理）；**b0.4 原厂借鉴**：`wake.ww` oneshot 唤醒词段裁剪（真实模型「龙猫龙猫+回桌面」裁剪后 `exact 1.0`，不裁剪 `contains 0.429`）、`partial{wake:true}` 预反馈（33 ms 到端）、`src/interrupt` 日志、`hello/ping diag` 诊断上报并在管理页设备行展示；**60 项测试全过**；真实模型 64 条两遍命中 **62/64（96.9%）**、ep→final 179–295 ms、并发会话期间 ping max ≤67 ms（`BENCH.md` §5、§6）；**Docker 镜像与 fnOS fpk 已打包**（`dist/ dingvoice-nas_0.4.0_docker.tar.gz`、`dist-fpk/dingvoice-nas_0.4.0_x86.fpk`，见 `packaging/fnos/README.md`；WSL 下容器冒烟 + fpk 生命周期模拟 + `sim_client` 真实识别通过）；**NAS 真机实测待做** |
| `client/` 叮当端 B App | **未开始**（下一步）；见 `client/README.md` |

## 目录

```
plan-b-nas/
├── README.md                     ← 本文件
├── protocol/
│   └── protocol-v1.md            ← 端↔NAS 协议 v1：帧格式 / 消息 / 时序 / 错误码 / 示例
├── server/                       ← NAS 服务端（Python 3.11+；核心零第三方依赖；sherpa-onnx 可选）
│   ├── README.md                 ← 运行 / 自测 / 设计 / 已知限制
│   ├── BENCH.md                  ← 基准：v1 准确率/时延 + v2 通信稳定性/响应及时性（§5）
│   ├── Dockerfile / docker-compose.yml / requirements.txt / .dockerignore / VERSION
│   ├── config.example.json       ← 复制为 config.json
│   ├── commands.json             ← B 权威命令表
│   ├── app/                      ← main / config / protocol / net / session / vad / asr / nlu / admin / tts
│   ├── models/                   ← 模型（streaming-zipformer、sense-voice；不进镜像）
│   └── tests/                    ← test_nlu / test_protocol / sim_client / net_stability / soak_heartbeat / bench_two_pass
├── packaging/fnos/               ← Docker 镜像与 fnOS fpk 打包（build-image.sh / build.py / make-fpk.bat / 模板 / README）
├── dist/                         ← Docker 离线镜像 dingvoice-nas_0.4.0_docker.tar.gz
├── dist-fpk/                     ← fnOS 安装包 dingvoice-nas_0.4.0_x86.fpk
└── client/                       ← 叮当端 B App（未开始）
    └── README.md                 ← 设计：包名、模块、NetClient、兜底、UI、端点反馈
```

## 实施顺序与进度（详见方案 §10）

1. **P0 链路打通**：服务端 ✅（mock 识别下端到端通过 `sim_client` 与 60 项测试；`net_stability.py` 6/6；回环 soak 12 s / 24 ping：P50 0.58 ms、P95 1.11 ms、0 断流）；端侧 `NetClient` + 采集上行 ⏳ 未开始。
2. **P1 识别**：服务端流程与适配器 ✅（流式 zipformer + 两遍 SenseVoice + 能量端点 + `partial{sp/ep}` 反馈分层）；✅ 本机真实模型验证通过（64 条两遍命中 62/64）并完成优化 v1；✅ b0.3 通信加固：ep 先 flush、重识别线程池、drain 超时、稳定性压测 6/6（`BENCH.md` §5）；✅ b0.4 原厂借鉴协议扩展（oneshot 裁剪 / 唤醒预反馈 / diag 上报，`BENCH.md` §6）；✅ Docker 镜像 + fnOS fpk 打包（WSL 容器冒烟、fpk 生命周期模拟 + `sim_client` 真实识别通过）；⏳ NAS 真机实测、⏳ B 自建整句语料与更多声学条件 A/B。
3. **P2 理解与执行**：服务端 ✅（`commands.json` + NLU + `final{dsl}` + `ack` 记录）；⏳ 端侧 B 的 DSL 执行器（含 `volume.set` / `volume.mute` / `brightness.set` / `back` / `cancel` / `wait` / `keyevent` 等 B 动词）与真机全通。
4. **P3 兜底与配置**：服务端 ✅ L1 设备管理页（b0.3：添加设备发 token / 禁用 / 轮换 / 状态与最近结果 / 活动日志）；⏳ 端侧引导卡（NAS 地址/端口/token、连接测试）、状态行识别文本、NAS 离线本地兜底 6 条。
5. **P4 可选**：TTS 语音播报（已定 D11 不做）、多设备并发。

## 约定

- 与 A 解耦：**模型选型、指令集、DSL、命令表、协议全部由 B 独立设计**，不复制 A 的 `commands.json` 与 KWS 参数，A 只作设计参考（详见 `../docs/scheme-b-nas.md` §5、§12）。
- 设备端仍遵守：未经用户同意不在真机主动升音量、放音或改动可感知状态；安装、只读日志、root 拉起服务默认允许。
- 工具链沿用原工作区 `.tools`（`DV_TOOLS` 可覆盖）；B 的 App 构建脚本从 A 复制 `build.sh` 后改包名/签名/源码路径即可，不引入 Gradle。
- 服务端开发自测可直接用 A 目录的 `.venv`（含 `sherpa_onnx 2.0.4`、`numpy`、`soundfile`）。
