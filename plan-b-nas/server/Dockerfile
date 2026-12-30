# 龙猫语音助手 · NAS 版（方案 B）服务端镜像
# 构建: docker build -t dingvoice-nas:0.4.0 .
# 运行: 见 docker-compose.yml；或 docker run -p 8765:8765 -p 8766:8766 -p 8767:8767 \
#       -v "$PWD/config.json:/app/config.json:ro" -v "$PWD/commands.json:/app/commands.json:ro" \
#       -v "$PWD/models:/app/models:ro" -v "$PWD/data:/app/data" dingvoice-nas:0.4.0
#
# 国内网络拉不动/装不上时用 build-arg 覆盖：
#   docker build --build-arg BASE_IMAGE=docker.m.daocloud.io/library/python:3.11-slim \
#                --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple -t dingvoice-nas:0.4.0 .
ARG BASE_IMAGE=python:3.11-slim
FROM ${BASE_IMAGE}

# 只对后面的 RUN 生效；默认官方源，可用 --build-arg 换镜像源
ARG PIP_INDEX_URL=https://pypi.org/simple

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai

WORKDIR /app

# tzdata 让 TZ=Asia/Shanghai 生效（日志/按日 JSONL 使用北京时间）
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" -r requirements.txt

COPY app ./app
COPY commands.json config.example.json VERSION ./

# 模型与数据不进镜像：compose / fpk 把 ./models、./data、./config.json 挂进来
RUN mkdir -p /app/models /app/data/logs /app/data/audio

EXPOSE 8765 8766 8767

HEALTHCHECK --interval=30s --timeout=3s --start-period=15s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8766/health', timeout=2).status == 200 else 1)"

CMD ["python", "-m", "app.main", "--config", "/app/config.json"]
