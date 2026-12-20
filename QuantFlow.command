#!/bin/zsh
# Start one local service for this macOS login session. No login item is installed.
set -euo pipefail
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"
label=local.quantflow.dashboard
domain="gui/$(id -u)"
address=http://127.0.0.1:8765
job="$PWD/.data/$label.plist"
mode="${1:-open}"

if [[ "$mode" == stop ]]; then
  if launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootout "$domain/$label"
  fi
  echo "QuantFlow 已停止"
  exit 0
fi
if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
  if lsof -nP -iTCP:8765 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "端口 8765 正在使用，请检查已有进程。"
    exit 1
  fi
  if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import uvicorn,quant.app' >/dev/null 2>&1; then
    uv sync --locked --python 3.12
  fi
  if [[ ! -f web/dist/index.html ]]; then
    (cd web && npm ci && npm run build)
  fi
  mkdir -p .data
  .venv/bin/python - "$job" "$label" <<'PY'
import plistlib, sys
from pathlib import Path

home = Path.cwd()
log = str(home / ".data" / "service.log")
with open(sys.argv[1], "wb") as f:
    plistlib.dump({
        "Label": sys.argv[2],
        "ProgramArguments": [str(home / ".venv/bin/python"), "-m", "uvicorn", "quant.app:app",
                             "--host", "127.0.0.1", "--port", "8765", "--no-access-log"],
        "WorkingDirectory": str(home),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "StandardErrorPath": log,
        "StandardOutPath": log,
    }, f)
PY
  launchctl bootstrap "$domain" "$job"
fi
for n in {1..50}; do
  if curl -fs --max-time 1 "$address/api/dashboard" >/dev/null; then
    echo "QuantFlow 已启动 $address"
    if [[ "$mode" == open ]]; then open "$address"; fi
    exit 0
  fi
  sleep 0.3
done
echo "启动未完成，请查看 .data/service.log"
exit 1
