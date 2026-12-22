#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

PORT="${MODEL_PROBE_PORT:-8790}"
HOST="${MODEL_PROBE_HOST:-127.0.0.1}"

if [ ! -d ".venv" ]; then
  echo "[setup] 创建独立虚拟环境 .venv"
  if command -v uv >/dev/null 2>&1; then
    uv venv .venv --python "${PYTHON:-python3}"
  else
    python3 -m venv .venv
  fi
fi

if command -v uv >/dev/null 2>&1; then
  echo "[setup] 同步 Python 依赖（uv）"
  uv pip install --python .venv/bin/python -q -r requirements.txt
else
  echo "[setup] 同步 Python 依赖（pip）"
  ./.venv/bin/python -m pip install -q -r requirements.txt
fi

if [ ! -d "app/static/dist" ] && [ -d "web" ]; then
  echo "[setup] 检测到前端尚未构建，正在构建 web -> app/static/dist"
  if command -v pnpm >/dev/null 2>&1; then
    (cd web && pnpm install --frozen-lockfile 2>/dev/null || pnpm install)
    (cd web && pnpm build)
  else
    (cd web && npm install && npm run build)
  fi
fi

if [ ! -f ".env" ] && [ -f ".env.example" ]; then
  cp .env.example .env
fi

echo "[start] Model Probe 已启动：http://${HOST}:${PORT}"
exec ./.venv/bin/python -m uvicorn app.main:app --host "$HOST" --port "$PORT" --reload --reload-dir app
