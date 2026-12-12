#!/bin/bash
set -e
cd "$(dirname "$0")"

PORT="${PORT:-8001}"

if lsof -i :"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
  echo "❌ المنفذ $PORT مستخدم حالياً من عملية أخرى:"
  lsof -i :"$PORT" -sTCP:LISTEN -n -P
  echo "يمكنك تشغيل الخادم على منفذ آخر عبر: PORT=8002 ./run_dashboard.sh"
  exit 1
fi

if [ -d ".pgdata" ]; then
  if ! pg_ctl -D .pgdata status >/dev/null 2>&1; then
    echo "Starting dedicated PostgreSQL cluster (.pgdata) on port 55432 ..."
    pg_ctl -D .pgdata -l .pgdata/postgres.log -o "-p 55432 -k $(pwd)/.pgdata" start
  fi
fi

source .venv/bin/activate
echo "Starting SHANZA (TStore) Admin Dashboard on http://localhost:${PORT} ..."
python -m uvicorn server:app --host 0.0.0.0 --port "$PORT" --reload
