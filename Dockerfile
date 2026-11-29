# 单镜像交付（HYG-03）：构建前端 → FastAPI StaticFiles 托管 → 一个容器提供 API + 看板
FROM node:22-alpine AS frontend
WORKDIR /fe
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir uv && uv export --frozen --no-hashes --all-extras -o requirements.lock && pip install --no-cache-dir -r requirements.lock && pip install --no-cache-dir . --no-deps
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
CMD ["python", "-m", "uvicorn", "--factory", "agent_workbench.api.main:create_app", "--host", "0.0.0.0", "--port", "8000"]