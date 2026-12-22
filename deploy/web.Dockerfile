# StoryVision Web 工作台镜像：只包含 Web 代码、Python 依赖与 FFmpeg。
# 不含 Tela 二进制/模型权重，不申请 GPU；Tela + pi-H3 1.5 由宿主机 tela-serve.service 提供。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STORYVISION_WEB_PORT=8767 \
    STORYVISION_TELA_MODE=http \
    HOME=/tmp/storyvision-home

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts
# 可选：--build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple 走国内源
ARG PIP_INDEX_URL
RUN pip install --no-cache-dir --timeout 60 --retries 5 '.[web]'
# 固定版本的 go-music-dl / go-novel-dl 爬虫工具（SHA-256 校验），供音乐/小说搜索
RUN python scripts/install_crawler_tools.py

# 兜底配置；compose 会用宿主机 storyvision.yaml 只读覆盖同一路径
COPY storyvision.yaml ./storyvision.yaml
RUN mkdir -p /app/artifacts/web /app/out /tmp/storyvision-home

EXPOSE 8767
CMD ["storyvision-web"]
