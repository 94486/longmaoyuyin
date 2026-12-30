#!/usr/bin/env bash
# 在 WSL / Linux 上构建 dingvoice-nas 镜像：构建 → 冒烟测试 → 导出离线镜像
#
# 用法（在 WSL 里）：
#   bash packaging/fnos/build-image.sh                # 构建 + 冒烟
#   bash packaging/fnos/build-image.sh --save         # 另外导出 .out/dingvoice-nas-image.tar
#   bash packaging/fnos/build-image.sh --save --no-smoke
#
# 可选参数：
#   --save         构建成功后导出 .out/dingvoice-nas-image.tar（供 --with-image 使用）
#   --no-save      只构建不导出
#   --no-smoke     跳过容器冒烟测试
#   --no-cache     构建时不使用缓存
#   --tag NAME     自定义镜像 tag（默认 dingvoice-nas:<VERSION>）
#   --port N       冒烟测试映射到宿主机的起始端口（默认 18765；占用 N / N+1 / N+2）
#   -h, --help     显示本帮助
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"        # plan-b-nas/
SERVER="$ROOT/server"
OUT_DIR="$SCRIPT_DIR/.out"

VERSION="$(tr -d '\r\n ' < "$SERVER/VERSION")"
TAG="dingvoice-nas:$VERSION"
SAVE=0
SMOKE=1
NO_CACHE=0
PORT="${FNOS_SMOKE_PORT:-18765}"
SMOKE_NAME="dingvoice-nas-smoke-$$"
SMOKE_DIR=""

if [ -t 1 ]; then
    C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_DIM=$'\033[2m'; C_END=$'\033[0m'
else
    C_OK=""; C_WARN=""; C_ERR=""; C_DIM=""; C_END=""
fi
# 日志一律走 stderr：stdout 只留数据（prepare_context 用 $(...) 取路径）
step() { printf '\n%s==> %s%s\n' "$C_DIM" "$*" "$C_END" >&2; }
ok()   { printf '%s  ok%s %s\n' "$C_OK" "$C_END" "$*" >&2; }
warn() { printf '%s  !!%s %s\n' "$C_WARN" "$C_END" "$*" >&2; }
die()  { printf '%s  xx%s %s\n' "$C_ERR" "$C_END" "$*" >&2; exit 1; }

usage() {
    sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
}

cleanup() {
    if [ -n "$SMOKE_DIR" ]; then
        docker rm -f "$SMOKE_NAME" >/dev/null 2>&1 || true
        rm -rf "$SMOKE_DIR" 2>/dev/null || true
    fi
}
trap cleanup EXIT

while [ $# -gt 0 ]; do
    case "$1" in
        --save)     SAVE=1; shift ;;
        --no-save)  SAVE=0; shift ;;
        --no-smoke) SMOKE=0; shift ;;
        --no-cache) NO_CACHE=1; shift ;;
        --tag)      TAG="${2:?--tag 需要参数}"; shift 2 ;;
        --port)     PORT="${2:?--port 需要参数}"; shift 2 ;;
        -h|--help)  usage; exit 0 ;;
        *)          die "未知参数：$1（用 --help 查看用法）" ;;
    esac
done

need_docker() {
    command -v docker >/dev/null 2>&1 || die "未找到 docker。Debian 里先装：apt install -y docker.io"
    docker info >/dev/null 2>&1 && return 0

    step "Docker 守护进程未运行，尝试启动"
    if command -v systemctl >/dev/null 2>&1 && systemctl start docker >/dev/null 2>&1; then
        :
    elif command -v service >/dev/null 2>&1 && service docker start >/dev/null 2>&1; then
        :
    else
        nohup dockerd >/tmp/dockerd.log 2>&1 &
        warn "已后台启动 dockerd（日志 /tmp/dockerd.log）"
    fi

    for _ in $(seq 1 30); do
        docker info >/dev/null 2>&1 && { ok "Docker 已就绪"; return 0; }
        sleep 1
    done
    die "Docker 启动失败。手动执行：sudo service docker start，或查看 /tmp/dockerd.log"
}

# /mnt/d 这类 9p 路径构建慢且偶发权限问题，先复制到 WSL 本地盘。
# 只往 stdout 写最终路径，日志一律走 stderr。
prepare_context() {
    local copy=0
    case "$SERVER" in
        /mnt/*) copy=1 ;;
        *) [ "${FNOS_FORCE_LOCAL_CONTEXT:-0}" = "1" ] && copy=1 ;;
    esac

    if [ "$copy" != 1 ]; then
        printf '%s\n' "$SERVER"
        return 0
    fi

    local ctx="/var/tmp/dingvoice-nas-ctx"
    step "复制构建上下文到 WSL 本地盘（避开 /mnt 的 9p 性能损耗）"
    rm -rf "$ctx"; mkdir -p "$ctx"
    tar -C "$SERVER" -cf - \
        --exclude=./data --exclude=./models --exclude=./config.json \
        --exclude=./__pycache__ --exclude='*.pyc' --exclude='*.fpk' --exclude='*.tar' \
        . | tar -C "$ctx" -xf -
    ok "上下文：$ctx（$(du -sh "$ctx" | cut -f1)）"
    printf '%s\n' "$ctx"
}

build() {
    local ctx="$1"
    step "构建镜像 $TAG"
    local args=(build -t "$TAG"
        --label "org.opencontainers.image.title=龙猫语音助手 · NAS 版 服务端"
        --label "org.opencontainers.image.version=$VERSION")
    [ "$NO_CACHE" = 1 ] && args+=(--no-cache)
    # 国内网络：基础镜像与 PyPI 源可用环境变量覆盖，不必改 Dockerfile。
    BASE_IMAGE="${BASE_IMAGE:-}"
    PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
    [ -n "$BASE_IMAGE" ] && args+=(--build-arg "BASE_IMAGE=$BASE_IMAGE")
    [ -n "$PIP_INDEX_URL" ] && args+=(--build-arg "PIP_INDEX_URL=$PIP_INDEX_URL")
    docker "${args[@]}" "$ctx"

    local arch size
    arch="$(docker image inspect -f '{{.Architecture}}' "$TAG")"
    size="$(docker image inspect -f '{{.Size}}' "$TAG")"
    ok "镜像就绪：$TAG（$arch，$(awk -v b="$size" 'BEGIN{printf "%.1f MB", b/1048576}')）"
    [ "$arch" = "amd64" ] || warn "镜像架构是 $arch；飞牛 x86 版本需要 amd64，安装后可能起不来"
}

# 注意：冒烟测试只验证「容器能起来 + /health 正常应答 + 管理页可用」
# 真实语音识别端到端请用 server/tests/sim_client.py 对运行中的服务端另测。
smoke() {
    step "容器冒烟测试（宿主端口 127.0.0.1:$PORT/$((PORT + 1))/$((PORT + 2))）"
    [ -d "$SERVER/models/streaming-zipformer" ] || die "缺少模型目录：$SERVER/models/streaming-zipformer"
    [ -f "$SERVER/config.json" ] || die "缺少冒烟用配置：$SERVER/config.json（先 cp config.example.json config.json）"

    SMOKE_DIR="$(mktemp -d)"
    mkdir -p "$SMOKE_DIR/data"
    cp "$SERVER/config.json" "$SMOKE_DIR/config.json"
    # 模型拷到 WSL 本地盘（9p 上加载大模型很慢）
    cp -r "$SERVER/models" "$SMOKE_DIR/models"
    docker rm -f "$SMOKE_NAME" >/dev/null 2>&1 || true
    docker run -d --name "$SMOKE_NAME" \
        -p "127.0.0.1:$PORT:8765" \
        -p "127.0.0.1:$((PORT + 1)):8766" \
        -p "127.0.0.1:$((PORT + 2)):8767" \
        -e TZ=Asia/Shanghai \
        -v "$SMOKE_DIR/config.json:/app/config.json:ro" \
        -v "$SMOKE_DIR/models:/app/models:ro" \
        -v "$SMOKE_DIR/data:/app/data" \
        "$TAG" >/dev/null

    local ready=0 i status
    for i in $(seq 1 90); do
        status="$(docker inspect -f '{{.State.Status}}' "$SMOKE_NAME" 2>/dev/null || echo missing)"
        [ "$status" = "running" ] || break
        if docker exec "$SMOKE_NAME" python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8766/health', timeout=2).status == 200 else 1)" >/dev/null 2>&1; then
            ready=1; break
        fi
        sleep 1
    done
    if [ "$ready" != "1" ]; then
        docker logs --tail 40 "$SMOKE_NAME" 2>&1 | sed 's/^/      /' || true
        die "服务端未就绪（容器状态：$status）。日志见上"
    fi
    ok "服务端 /health 就绪"

    # 容器内跑一遍健康检查断言：真实模型已加载、两遍识别开启、管理页监听
    docker exec -i "$SMOKE_NAME" python - <<'PY'
import json, sys, urllib.request

import numpy, pypinyin, sherpa_onnx
print("      deps:", "sherpa_onnx", sherpa_onnx.__version__, "| numpy", numpy.__version__, "| pypinyin", pypinyin.__version__)

def get(url, headers=None):
    r = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(r, timeout=5) as resp:
        return resp.status, resp.read()

status, body = get("http://127.0.0.1:8766/health")
health = json.loads(body)
print("      /health:", json.dumps(health, ensure_ascii=False))
assert status == 200 and health.get("ok") is True, health
assert "streaming-zipformer" in health.get("asr", ""), health
assert health.get("two_pass") is True, health
assert health.get("admin") is True, health
assert health.get("nlu", {}).get("cmds", 0) >= 21, health
print("      health 断言通过（真实模型 + 两遍识别 + 管理页）")
PY
    ok "健康检查断言通过"

    docker rm -f "$SMOKE_NAME" >/dev/null 2>&1 || true
    rm -rf "$SMOKE_DIR" 2>/dev/null || true
    SMOKE_DIR=""
}

save_image() {
    step "导出离线镜像"
    mkdir -p "$OUT_DIR"
    local tar="$OUT_DIR/dingvoice-nas-image.tar"
    rm -f "$tar"
    docker save -o "$tar" "$TAG"
    ok "$tar（$(du -h "$tar" | cut -f1)）"
}

main() {
    printf '%s\n' "项目：$SERVER"
    printf '%s\n' "版本：$VERSION   镜像：$TAG"
    need_docker
    local ctx
    ctx="$(prepare_context)"
    build "$ctx"
    [ "$SMOKE" = 1 ] && smoke
    [ "$SAVE" = 1 ] && save_image

    printf '\n%s构建完成%s\n' "$C_OK" "$C_END"
    if [ "$SAVE" = 1 ]; then
        printf '  下一步：python packaging/fnos/build.py --with-image\n'
        printf '          或在 Windows 上双击 make-fpk.bat\n'
    else
        printf '  想生成离线安装包，重跑并加 --save，或直接双击 make-fpk.bat\n'
    fi
}

main
