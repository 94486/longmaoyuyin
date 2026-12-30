# plan-b-nas 打包：Docker 镜像 + fnOS fpk

> 把「龙猫语音助手 · NAS 版」服务端（`plan-b-nas/server`，0.4.0 / 协议 b0.4）打成两种可直接部署的包：
> 1. **Docker 离线镜像** `plan-b-nas/dist/dingvoice-nas_0.4.0_docker.tar.gz`（`docker load` 即用）
> 2. **fnOS 安装包** `plan-b-nas/dist-fpk/dingvoice-nas_0.4.0_x86.fpk`（自带镜像 + 识别模型，应用中心手动安装）
>
> 打包方式：WSL Docker 构建 → 镜像 tar → fpk 内嵌；cmd/main 自管容器，不用 docker-project。

## 当前产物（2026-12-30）

| 产物 | 大小 | SHA256 |
|---|---|---|
| `dist-fpk/dingvoice-nas_0.4.0_x86.fpk` | 418,408,005 B（399 MiB） | `e6808f533a28973e33bc46671d2562e2fbfc80b596c431054cd0ec6fdf501962` |
| `dist/dingvoice-nas_0.4.0_docker.tar.gz` | 88,853,741 B（84.7 MiB） | `d7cf5a9fde72aa769a7e4f844b8dfca7a2bed7845d51aa9ca46550c96210539d` |
| `packaging/fnos/.out/dingvoice-nas-image.tar`（中间产物，打包用） | 89,462,784 B（85.3 MiB） | 镜像 `dingvoice-nas:0.4.0`（amd64，解包 357 MB） |

镜像内容：`python:3.11-slim` + `sherpa-onnx 2.0.4` + `numpy 2.4.6` + `pypinyin 0.56.0` + `tzdata` + `app/` + `commands.json` + `config.example.json` + `VERSION`。
fpk 内含：Docker 镜像 tar（85.3 MB）、`models/streaming-zipformer`（189 MB）+ `models/sense-voice`（228 MB）、模板/脚本/图标/UI 配置。

## 目录结构

```
plan-b-nas/
├── server/                         # 服务端源码（被打包的内容）
│   ├── VERSION                     # 0.4.0（fpk version 与镜像 tag 的唯一来源，x.y.z）
│   ├── Dockerfile                  # 支持 BASE_IMAGE / PIP_INDEX_URL 两个 build-arg；含 HEALTHCHECK
│   ├── docker-compose.yml          # 普通 Linux / NAS 上源码构建运行用（image: dingvoice-nas:0.4.0）
│   └── requirements.txt            # sherpa-onnx / numpy / pypinyin
├── packaging/fnos/
│   ├── README.md                   # 本文件
│   ├── build-image.sh              # WSL/Linux：构建镜像 → 容器冒烟 → 导出 .out/dingvoice-nas-image.tar
│   ├── build.py                    # 纯标准库：stage 模板+镜像+模型 → fnpack → 修权限 → 校验 → dist-fpk
│   ├── make-fpk.bat                # Windows 一键：WSL 构建镜像 + 打完整 fpk
│   ├── build-fpk.bat               # Windows：只打包（复用 .out 镜像）
│   ├── bin/fnpack.exe              # fnOS 官方打包工具 1.2.3（不入库，请自行从 fnOS 获取后放到此路径）
│   ├── icon.png                    # 图标源（192px，与方案 A 同源品牌图）
│   └── dingvoice-nas/              # fpk 模板（不带大文件；{{VERSION}} 在打包时渲染）
│       ├── manifest                # appname=dingvoice-nas / display_name=龙猫语音助手 · NAS 版 / platform=x86 / service_port=8767
│       ├── ICON.PNG、ICON_256.PNG   # 64 / 256 图标
│       ├── config/{privilege,resource}
│       ├── wizard/.gitkeep
│       ├── cmd/{main, install_init, install_callback, uninstall_init, uninstall_callback, upgrade_init, upgrade_callback, config_init, config_callback}
│       └── app/
│           ├── config.template.json        # 首次启动模板（admin.password=__ADMIN_PASSWORD__，随机替换）
│           ├── ui/config                   # 桌面图标：type=url / http / 8767 / "/"
│           ├── ui/images/icon_{64,256}.png
│           ├── docker/docker-compose.yaml  # 仅供参考，fnOS 不用 compose
│           └── （打包时拷入 commands.json、models/、docker/dingvoice-nas-image.tar）
├── dist-fpk/                       # fpk 交付物（old/ 存同版本旧包）
└── dist/                           # Docker 离线镜像交付物
```

## 构建

### 前置

- Windows + **WSL（Debian，带 Docker）**：镜像构建与冒烟在 WSL 里做（`build-image.sh` 会自动准备 `/var/tmp` 本地构建上下文、`docker load` 缓存标记等）。
- Windows Python 3.10+：只跑 `build.py`（纯标准库，不需要 Pillow；图标已预生成）。
- 模型已放在 `server/models/`（见 `server/models/README.md`）；`server/config.json` 存在（冒烟用）。

### 一键（Windows）

```bat
packaging\fnos\make-fpk.bat                :: WSL 构建镜像+冒烟 → 打完整 fpk（内嵌镜像+模型）
packaging\fnos\make-fpk.bat --pack-only    :: 跳过镜像构建，直接用 .out 里已有 tar 打包
packaging\fnos\build-fpk.bat               :: 只打包（有 .out 镜像自动嵌入）
```

### 分步（WSL / 命令行）

```bash
# 1) WSL Debian 里构建镜像 + 冒烟 + 导出 .out/dingvoice-nas-image.tar
wsl -d Debian -u root bash ./plan-b-nas/packaging/fnos/build-image.sh --save
#    （在 WSL 里进入 plan-b-nas 目录：bash packaging/fnos/build-image.sh --save）

# 2) Windows 上打 fpk（读取 server/VERSION=0.4.0；内嵌镜像+模型）
cd plan-b-nas
python packaging\fnos\build.py --check --with-image
python packaging\fnos\build.py --with-image

# 仅验证模板/脚本的轻量壳包（不嵌镜像/模型，几秒出包）：
python packaging\fnos\build.py --no-image --no-models --out %TEMP%\dingvoice_shell.fpk
```

`build-image.sh` 可选参数：`--save / --no-save / --no-smoke / --no-cache / --tag / --port`（冒烟起始端口，默认 18765）；环境变量 `BASE_IMAGE`、`PIP_INDEX_URL`（默认清华 PyPI）、`FNOS_WSL_DISTRO`（bat 用，默认 Debian）。
`build.py` 可选参数：`--check` 只自检、`--with-image` 强制嵌镜像（缺了报错）、`--no-image`、`--no-models`、`--keep-stage`、`--out`。
`build.py` 会把输出目录设为 `.build/fnpack-tmp` 传给 fnpack，避免受限环境里系统 TEMP 不可写导致 `fnpack build` Access denied。

### build.py 做了什么

1. 读 `server/VERSION`（必须 `x.y.z`）→ 复制模板到 `.build/dingvoice-nas` 并把所有 `{{VERSION}}` 渲染掉（manifest / cmd/main / compose）。
2. 拷入 `server/commands.json`；按需拷 `server/models/{streaming-zipformer,sense-voice}` → `app/models/`、`.out/dingvoice-nas-image.tar` → `app/docker/`；校验镜像 tar 的 RepoTags 含 `dingvoice-nas:0.4.0`。
3. `bin/fnpack.exe build` → 生成 `dingvoice-nas.fpk`。
4. 重写 tar.gz 权限位：`cmd/*` = 0755，其余 0644（Windows 打 tar 会丢 Unix 权限位，不修的话 fnOS 调不起 `cmd/main`）。
5. 校验：manifest 字段/版本/无残留占位符、`manifest.checksum == md5(app.tgz)`、`cmd/*` 可执行、`cmd/main` 的 IMAGE=0.4.0、`app.tgz` 内含 `ui/config`、icons、`config.template.json`、`commands.json`、`docker/dingvoice-nas-image.tar`、`models/...` 必需文件。
6. 输出 `dist-fpk/dingvoice-nas_0.4.0_x86.fpk`（同版本旧包自动移到 `dist-fpk/old/<name>_<时间戳>.fpk`）。

### 版本递增约定

改 `server/VERSION`（例如 0.4.0 → 0.4.1）→ 重新跑 `build-image.sh --save`（镜像 tag 跟着变）→ `build.py --with-image`。
fpk `manifest.version`、`cmd/main` 的 `IMAGE=dingvoice-nas:<ver>`、镜像 tar 的 RepoTag、输出文件名四处必须一致；不一致时 `build.py --check` 会拦下。
`docker-compose.yml` 里的 `image: dingvoice-nas:0.4.0` 需同步改（手工维护）。

## fpk 里发生了什么（fnOS 运行时）

`app.tgz` 解到 `${TRIM_APPDEST}`（如 `/vol1/@appcenter/dingvoice-nas/target`），内容：`commands.json`、`config.template.json`、`docker/dingvoice-nas-image.tar`、`models/`、`ui/`。`cmd/` 在 fpk 顶层由 fnOS 按生命周期调用。数据目录 `${TRIM_PKGVAR}`（默认 `/vol1/@appdata/dingvoice-nas`）。

| 事件 | 行为（`cmd/main` / hooks） |
|---|---|
| `install_init` | 检查 `docker` 命令存在（需先装 fnOS 的 Docker 应用），否则安装失败并提示 |
| `install_callback` | 空（镜像在首次 start 时 load，避免包管理器等待超时） |
| `start`（首次） | ① `docker load -i ${TRIM_APPDEST}/docker/dingvoice-nas-image.tar`（用 tar 的 `大小_修改时间` 记 `image.marker`，之后不重复 load；tag 对不上时从已有 `dingvoice-nas:*` 补别名）② 生成 `${TRIM_PKGVAR}/config.json`（由模板替换 `__ADMIN_PASSWORD__` 为 10 位随机 hex 口令，并 `chmod 600`）与 `commands.json` ③ `docker run -d --name dingvoice-nas --restart unless-stopped`，固定映射 `8765/8766/8767`、`TZ=Asia/Shanghai`、挂载 `config.json:ro` / `commands.json:ro` / `models:ro` / `${TRIM_PKGVAR}/data:/app/data` ④ 轮询容器内 `/health`（最多 60 s）就绪才 exit 0；失败把 `docker logs --tail 50` 写进 `main.log` 并写摘要到 `$TRIM_TEMP_LOGFILE` |
| `start`（已运行同版本） | 直接 exit 0（幂等） |
| `start`（升级后旧容器还在跑旧镜像） | 检测 `docker inspect .Config.Image != 期望 IMAGE` → `docker rm -f` 后用新镜像重建 |
| `stop` | `docker stop` + `docker rm -f`；exit 0 |
| `status` | 容器 `State.Running == true` → 0，否则 3（fnOS 靠这个判断运行状态） |
| `uninstall_init` | `docker rm -f dingvoice-nas`；`${TRIM_PKGVAR}` 数据目录与本地镜像保留（可重装复用） |
| `upgrade_init/callback`、`config_init/callback` | 空（升级重建由 `start` 处理） |

运行期路径与端口：

| 项 | 位置 / 值 |
|---|---|
| 设备协议 | TCP `8765`（`0.0.0.0`，局域网） |
| 健康检查 | `http://<NAS-IP>:8766/health`（JSON；`asr`、`two_pass`、`admin` 等） |
| L1 管理页 | `http://<NAS-IP>:8767/`（口令 = `${TRIM_PKGVAR}/config.json` 的 `admin.password`） |
| 桌面图标 | `http://<浏览器地址栏主机名>:8767/`（`ui/config`: `type=url`、`protocol=http`、`port=8767`、`url=/`；**仅局域网直连可用**，fnConnect HTTPS 域名下点图标无法访问，请直接用 IP 或自行反代） |
| 配置 / 命令表 | `${TRIM_PKGVAR}/config.json`、`${TRIM_PKGVAR}/commands.json`（改完应用中心重启应用生效） |
| 日志 / 数据 | `${TRIM_PKGVAR}/main.log`（生命周期日志；含 `ADMIN PASSWORD = ...`）、`${TRIM_PKGVAR}/data/logs/*.jsonl`、`${TRIM_PKGVAR}/data/devices.json` |
| 识别模型 | `${TRIM_APPDEST}/models/{streaming-zipformer,sense-voice}`（只读挂载到容器 `/app/models`） |
| Docker 容器 | 名称 `dingvoice-nas`，镜像 `dingvoice-nas:0.4.0`，`--restart unless-stopped`，日志 json-file `10m×3` |

首次安装后要做的：浏览器打开 `http://<NAS-IP>:8767/`，用 `grep 'ADMIN PASSWORD' /vol1/@appdata/dingvoice-nas/main.log`（或 `cat /vol1/@appdata/dingvoice-nas/config.json`）里的口令登录；在管理页把默认示例设备 `SN-DEMO-0001` 的 token 轮换/新增自己的设备（默认模板里的 token 是示例 `0123456789abcdef`，真机接入前必须改）。改 `config.json`（如线程数、`admin.password`、`log.save_audio`）后到应用中心停止再启动即可（配置是启动时读的）。

## 手动 Docker 方式（不走 fpk）

```bash
# 在 NAS 上导入离线镜像（tar.gz 可直接给 docker load）
docker load -i dingvoice-nas_0.4.0_docker.tar.gz
# 或从源码构建：cd server && docker compose up -d --build
```

`docker run` 参考（与 fpk 内一致）：
```bash
docker run -d --name dingvoice-nas --restart unless-stopped \
  -p 8765:8765 -p 8766:8766 -p 8767:8767 -e TZ=Asia/Shanghai \
  -v /path/config.json:/app/config.json:ro \
  -v /path/commands.json:/app/commands.json:ro \
  -v /path/models:/app/models:ro \
  -v /path/data:/app/data \
  dingvoice-nas:0.4.0
```
`config.json` 里 `asr.model_dir` 用相对路径 `./models/streaming-zipformer`、`./models/sense-voice`（在容器里相对 `/app` 解析）；`log.dir`、`admin.registry` 用 `./data/...`。

## 已验证（2026-12-30，WSL Debian x86_64 + Docker 29.9.2）

- **镜像构建 + 容器冒烟**（`build-image.sh --save`）：amd64 357.3 MB；`sherpa_onnx 2.0.4 / numpy 2.4.6 / pypinyin 0.56.0`；`/health` 返回 `{"ok":true,"server":"b0.4","asr":"streaming-zipformer:streaming-zipformer+rescore:sense_voice","two_pass":true,"nlu":{"cmds":21,"says":225,"patterns":7},"admin":true}`；`/health` 断言与 `cmd/*` 权限校验通过。
- **fpk 打包校验**：`manifest.checksum == md5(app.tgz)`；`cmd/*` 均 0755；`app.tgz` 含 image tar 85.3 MB + models 418 MB；`cmd/main` 内 `IMAGE=dingvoice-nas:0.4.0`；输出 399 MiB。
- **模拟 fnOS 安装布局实测**（解 fpk → 解 app.tgz 到 TRIM_APPDEST → 设 `TRIM_*` 环境变量 → 跑 `cmd/main`）：
  - `cmd/main start` 首次：自动 `docker load`（内嵌 tar）→ 生成 `config.json`（随机 10 位 hex 口令）→ `docker run` → `/health` 就绪，全程 **5 s**；`status` 退出 0；`start` 再次执行幂等退出 0。
  - 管理页 `GET :8767/` → 200；`GET /api/overview`（带 `X-Admin-Password`）返回 `server.version=b0.4`、`two_pass=true`、设备注册表已从模板导入。
  - Windows 上用 `tests/sim_client.py` 对 fpk 启动的容器跑 `home__zh-CN-XiaoxiaoNeural__p0.wav`（实时节奏）：`hello_ok` → `partial` 逐字「回桌面」→ `partial{ep:true}` → `final {cmd:"home", dsl:["home"], match:"exact", score:1.0, lat:{ep:320, asr:73, total:393}}`，ep→final 93 ms。
  - `stop`（status=3、容器移除）、**升级重建**（先用 `dingvoice-nas:0.3.9` 假旧容器占名，`start` 检测镜像不一致自动重建为 `0.4.0` 且 `/health` 正常）、`uninstall_init`（容器移除、status=3）均通过。
- **Docker 交付物**：`.out/dingvoice-nas-image.tar` → `dist/dingvoice-nas_0.4.0_docker.tar.gz`（84.7 MiB，`docker load` 可读）。

## 待真机验证（本机没有 fnOS NAS，以下只能在 NAS 上做）

- [ ] 应用中心「设置 → 手动安装」导入 fpk：安装成功、图标出现、桌面图标打开管理页（LAN IP）、安装/启动耗时。
- [ ] 首次 start 在真机上的 `docker load` 耗时（85 MB 嵌入式镜像）与 `/health` 60 s 超时是否够（低配 CPU 加载模型可能更久）。
- [ ] 升级安装（0.4.0→更高版本）时应用中心是否先停旧容器、数据 `config.json`/`devices.json`/`logs` 是否保留。
- [ ] 卸载后数据目录保留、重装恢复。
- [ ] fnOS 上 `TRIM_APPDEST`/`TRIM_PKGVAR` 实际路径与默认值（脚本里用环境变量，路径含空格/卷号也兼容）。
- [ ] 真机 B 端 App 通过 8765 接入、管理页设备在线状态。
- [ ] 远程（fnConnect HTTPS）桌面图标不可用：仅局域网 IP 直连；如需远程访问管理页，自行反代 8767（不要把 8765 暴露公网）。

## 排障

```bash
# 看生命周期日志（路径一般是 /vol1/@appdata/dingvoice-nas/main.log）
grep -E '=== start ===|ADMIN PASSWORD|docker load|health ready' /vol1/@appdata/dingvoice-nas/main.log
docker ps -a --filter name=dingvoice-nas
docker logs --tail 80 dingvoice-nas
cat /vol1/@appdata/dingvoice-nas/config.json
```
- `start` 报 "未找到 docker"：fnOS 需先安装并启用「Docker」应用。
- 端口占用：`8765/8766/8767` 任一被占会导致 `docker run` 失败，`main.log` 会记 `docker run` 输出与端口绑定错误。
- `docker load` 后仍无镜像：确认 fpk 是完整包（399 MiB 左右，不是壳包）且 `manifest.version` 与 `cmd/main` 的 `IMAGE` 一致。
- 桌面图标 404/打不开：确认管理页已启动（`admin.enabled=true` 且 `admin.password` 非空；首次启动会自动生成）。
- 不要用 `bash cmd/main stop` 后再看 status：fnOS 判定依赖 `docker inspect`；`stop` 会 `docker rm -f`，status 为 3 是预期。
