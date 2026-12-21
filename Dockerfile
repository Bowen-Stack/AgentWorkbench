# syntax=docker/dockerfile:1
# 单镜像交付（HYG-03）：构建前端 → FastAPI StaticFiles 托管 → 一个容器提供 API + 看板
# 基础镜像按 digest 固定，杜绝 tag 漂移；升级时用 docker buildx imagetools inspect 解析最新值。
FROM node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
WORKDIR /app
# 基础镜像按 digest 固定后，Debian 稳定版的安全更新仍会持续发布；构建时升级一层，
# 避免镜像扫描命中「已有修复版本但基础层尚未重建」的 CRITICAL/HIGH。
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
        -o Dpkg::Options::="--force-confdef" \
        -o Dpkg::Options::="--force-confold" \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
# uv 版本固定（C-E-008）：--frozen 只锁解析输入，不锁导出工具本身；升级时与
# uv.lock 重导出、镜像构建一起验证。
# pip / setuptools / uv 都固定到确切版本（构建工具版本也会影响解析与安装行为）；
# pip 与 setuptools 同时升级离开基础镜像自带的老版本（CVE-2026-6357 / CVE-2026-8643、
# CVE-2025-47273 等）。uv export 默认带出 uv.lock 中的哈希，pip install
# --require-hashes 在安装时逐个校验下载包的哈希，防止依赖被替换。
# uv 只在构建期用于导出锁文件，装完依赖后即卸载：运行时不需要它，留在镜像里只会
# 增加体积，并让镜像扫描把二进制里的版本字符串误报成 Python 包漏洞。
RUN python -m pip install --no-cache-dir pip==26.3.1 setuptools==84.2.1 \
    && pip install --no-cache-dir uv==0.13.17 \
    && uv export --frozen --no-emit-project --all-extras -o requirements.lock \
    && pip install --no-cache-dir --require-hashes -r requirements.lock \
    && pip install --no-cache-dir . --no-deps \
    && pip uninstall --no-cache-dir -y uv
# 真实浏览器（生产默认 AW_BROWSER_MODE=playwright）：安装 Chromium 及其系统依赖。
# Playwright CLI 自带的 Node 驱动需要 libatomic1（slim 基础镜像未包含），
# 先安装它，再由 `playwright install --with-deps` 安装其余系统库与 Chromium。
# 浏览器下载与 apt 安装需要构建期联网；路径固定到 /ms-playwright 并对非 root 用户可读。
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m playwright install --with-deps chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/*
COPY --from=frontend /fe/dist ./frontend/dist
# L22：以非 root 用户运行（容器内建用户 + 数据目录写入权限）。
# 必须显式创建 /app/artifacts 并 chown：docker-compose 把命名卷挂到该路径，
# 若镜像里目录不存在，Docker 会以 root 创建挂载点，导致 awb 用户无法在其中
# 建 SQLite（unable to open database file）。镜像里有该目录且属主正确时，
# 命名卷首次挂载会继承 awb:awb，非 root 进程才能写入。
RUN useradd --create-home --uid 10001 awb \
    && mkdir -p /app/artifacts \
    && chown -R awb:awb /app
USER awb
EXPOSE 8000
# 容器内默认数据目录：与 WORKDIR 和命名卷挂载点保持一致，避免 wheel 安装后
# 相对路径被解析到 Python 安装目录。
ENV AW_ARTIFACTS_DIR=/app/artifacts \
    AW_CHECKPOINT_DB=/app/artifacts/checkpoints.db \
    AW_STATE_DB=/app/artifacts/workbench.db
# C-G-001：镜像内与 CMD 保持同一绑定地址，Settings 校验据此强制 AW_API_KEY。
ENV AW_API_HOST=0.0.0.0
# 存活探针：/healthz 能响应即存活；不就绪探针由编排层另行配置 /readyz。
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)" || exit 1
# 代理头统一由应用按 AW_TRUSTED_PROXIES 解析；uvicorn 默认
# proxy_headers=True 会信任来自 127.0.0.1 的 X-Forwarded-For 并改写客户端地址，
# 会绕过 AW_TRUSTED_PROXIES 默认不信任代理头的策略，故显式关闭。
CMD ["python", "-m", "uvicorn", "--factory", "agent_workbench.api.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
