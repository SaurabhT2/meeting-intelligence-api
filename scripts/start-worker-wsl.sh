#!/usr/bin/env bash
set -Eeuo pipefail

REPO_DIR="${1:?Usage: start-worker-wsl.sh /mnt/c/path/to/whisper-platform-api}"
cd "$REPO_DIR"

echo
echo "Whisper GPU worker — WSL2 setup"
echo "Repository: $REPO_DIR"
echo

if ! command -v nvidia-smi >/dev/null 2>&1; then
  echo "ERROR: nvidia-smi is not available inside this WSL distribution."
  echo "Install/update the NVIDIA Windows driver with WSL2 GPU support, then run this script again."
  exit 2
fi

GPU_NAME="$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n 1)"
echo "GPU detected: $GPU_NAME"

if ! command -v python3 >/dev/null 2>&1 || ! python3 -m venv --help >/dev/null 2>&1; then
  echo "Installing Python, venv and build tools..."
  sudo apt-get update
  sudo apt-get install -y python3 python3-venv python3-pip build-essential
fi

PYTHON_VERSION="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "ERROR: Python 3.11 or newer is required; this WSL distribution has Python $PYTHON_VERSION."
  echo "Install Python 3.11+ in WSL2 and run this script again."
  exit 2
}

VENV_DIR="$HOME/.local/share/whisper-worker/venv"
ENV_DIR="$HOME/.config/whisper-worker"
ENV_FILE="$ENV_DIR/worker.env"
mkdir -p "$(dirname "$VENV_DIR")" "$ENV_DIR"
chmod 700 "$ENV_DIR"

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  python3 -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install -e "${REPO_DIR}[gpu]"

if [[ ! -f "$ENV_FILE" ]]; then
  echo
  echo "One-time credential setup:"
  echo "Supabase Dashboard > Project Settings > API Keys > Secret keys."
  echo "Use a server-side secret/service-role key. Do NOT use the publishable/anon key."
  read -r -s -p "Paste the Supabase server-side key (input hidden): " SERVICE_KEY
  echo
  if [[ "${#SERVICE_KEY}" -lt 30 ]]; then
    unset SERVICE_KEY
    echo "ERROR: The supplied key is too short. No credential file was created."
    exit 2
  fi
  umask 077
  SUPABASE_SERVICE_ROLE_KEY="$SERVICE_KEY" "$VENV_DIR/bin/python" - "$ENV_FILE" <<'PY'
import os
import sys
from pathlib import Path

path = Path(sys.argv[1])
key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
contents = (
    "SUPABASE_URL=https://nxkooahxizfbqgrsnvjd.supabase.co\n"
    f"SUPABASE_SERVICE_ROLE_KEY={key}\n"
    "AUDIO_STORAGE_BUCKET=meeting-audio\n"
    "WHISPER_MODEL_SIZE=medium\n"
    "WHISPER_DEVICE=cuda\n"
    "WHISPER_COMPUTE_TYPE=int8_float16\n"
    "WORKER_POLL_INTERVAL_SECONDS=2\n"
    "WORKER_LEASE_SECONDS=300\n"
    "WORKER_HEARTBEAT_SECONDS=60\n"
    "WORKER_RETRY_DELAY_SECONDS=30\n"
    "DIARIZATION_ENABLED=false\n"
)
path.write_text(contents, encoding="utf-8")
path.chmod(0o600)
PY
  unset SERVICE_KEY
fi

# Safely import the private env file into this shell without printing secrets.
eval "$("$VENV_DIR/bin/python" - "$ENV_FILE" <<'PY'
import shlex
import sys
from dotenv import dotenv_values

values = dotenv_values(sys.argv[1])
for name, value in values.items():
    if value is not None:
        print(f"export {name}={shlex.quote(value)}")
PY
)"

export LD_LIBRARY_PATH="$("$VENV_DIR/bin/python" - <<'PY'
import os
import nvidia.cublas
import nvidia.cudnn

cublas = os.path.dirname(nvidia.cublas.__path__[0]) + "/cublas/lib"
cudnn = os.path.dirname(nvidia.cudnn.__path__[0]) + "/cudnn/lib"
print(cublas + ":" + cudnn)
PY
):${LD_LIBRARY_PATH:-}"

echo
echo "Checking CUDA, Supabase credentials, job-table access and private storage..."
"$VENV_DIR/bin/python" -m app.worker.preflight

echo
echo "Starting the persistent Whisper worker."
echo "The first run may download the faster-whisper medium model."
echo "Keep this terminal open. Press Ctrl+C to stop the worker."
echo

exec "$VENV_DIR/bin/python" -m app.worker.runner
