#!/usr/bin/env bash
set -Eeuo pipefail

REPO_DIR="${1:?Usage: start-worker-wsl.sh /mnt/c/path/to/whisper-platform-api}"
WINDOWS_HOST_GATEWAY="${2:?The Windows WSL gateway address is required}"
MEETING_NOTES_BASE_URL="http://${WINDOWS_HOST_GATEWAY}:11436/v1"
MEETING_NOTES_MODEL="qwen2.5:7b"
MEETING_EMBEDDING_MODEL="nomic-embed-text"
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
    "MEETING_NOTES_MODEL=qwen2.5:7b\n"
    "MEETING_ASSISTANT_OWNER_ID=\n"
)
path.write_text(contents, encoding="utf-8")
path.chmod(0o600)
PY
  unset SERVICE_KEY
fi

CURRENT_ASSISTANT_OWNER_ID="$(sed -n 's/^MEETING_ASSISTANT_OWNER_ID=//p' "$ENV_FILE" | tail -n 1)"
if [[ -z "$CURRENT_ASSISTANT_OWNER_ID" ]]; then
  read -r -p "Supabase Auth user ID allowed for local assistant Q&A (blank disables Q&A): " ASSISTANT_OWNER_ID
  if [[ -n "$ASSISTANT_OWNER_ID" ]]; then
    MEETING_ASSISTANT_OWNER_ID="$ASSISTANT_OWNER_ID" "$VENV_DIR/bin/python" - "$ENV_FILE" <<'PY'
import os
import sys
from pathlib import Path

path = Path(sys.argv[1])
owner_id = os.environ["MEETING_ASSISTANT_OWNER_ID"]
lines = path.read_text(encoding="utf-8").splitlines()
lines = [line for line in lines if not line.startswith("MEETING_ASSISTANT_OWNER_ID=")]
lines.append(f"MEETING_ASSISTANT_OWNER_ID={owner_id}")
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
path.chmod(0o600)
PY
  fi
  unset ASSISTANT_OWNER_ID
fi

# Keep the Ollama endpoint local to the Windows/WSL virtual network. The Windows
# launcher binds a narrow relay to the WSL gateway; Ollama itself stays on 127.0.0.1.
"$VENV_DIR/bin/python" - "$ENV_FILE" "$MEETING_NOTES_BASE_URL" "$MEETING_NOTES_MODEL" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
base_url, model = sys.argv[2], sys.argv[3]
raw = path.read_text(encoding="utf-8") if path.exists() else ""
# Recover a config file written by the previous launcher, which escaped newlines
# instead of writing actual line breaks.
raw = raw.replace("\\n", "\n")
lines = raw.splitlines()
lines = [
    line for line in lines
    if not line.startswith(("MEETING_NOTES_BASE_URL=", "MEETING_NOTES_MODEL=", "MEETING_NOTES_API_KEY=", "MEETING_EMBEDDING_MODEL="))
]
lines.extend([
    f"MEETING_NOTES_BASE_URL={base_url}",
    f"MEETING_NOTES_MODEL={model}",
    "MEETING_NOTES_API_KEY=",
    "MEETING_EMBEDDING_MODEL=nomic-embed-text",
])
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
path.chmod(0o600)
PY

# Load the private worker configuration without printing its values.
# Keep this script checked out with LF endings; heredoc terminators require exact matches.
# The launcher writes this file with one KEY=value entry per line.
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

# Add the CUDA runtime libraries installed in the worker virtual environment.
CUDA_LIBRARY_PATH="$("$VENV_DIR/bin/python" -c 'import os, nvidia.cublas, nvidia.cudnn; print(os.path.dirname(nvidia.cublas.__path__[0]) + "/cublas/lib:" + os.path.dirname(nvidia.cudnn.__path__[0]) + "/cudnn/lib")')"
export LD_LIBRARY_PATH="$CUDA_LIBRARY_PATH:${LD_LIBRARY_PATH:-}"

echo
echo "Checking the local Ollama connection through the private Windows/WSL relay..."
"$VENV_DIR/bin/python" - <<'PY'
import os
import httpx

base_url = os.environ.get("MEETING_NOTES_BASE_URL")
model = os.environ.get("MEETING_NOTES_MODEL")
embedding_model = os.environ.get("MEETING_EMBEDDING_MODEL", "nomic-embed-text")
if not base_url or not model:
    raise SystemExit(
        "Worker configuration is missing MEETING_NOTES_BASE_URL or MEETING_NOTES_MODEL. "
        "The private worker.env file could not be loaded."
    )
base_url = base_url.removesuffix("/v1")
response = httpx.get(f"{base_url}/api/tags", timeout=10.0)
response.raise_for_status()
models = {item.get("name", "") for item in response.json().get("models", [])}
missing = [
    name for name in (model, embedding_model)
    if not any(installed == name or installed.startswith(name + ":") for installed in models)
]
if missing:
    available = ", ".join(sorted(models)) or "none"
    raise SystemExit(
        f"Required Ollama model(s) {', '.join(missing)} are not installed. "
        f"Available models: {available}"
    )
print(f"Ollama reachable; models '{model}' and '{embedding_model}' are installed.")
PY

echo
echo "Checking CUDA, Supabase credentials, job-table access and private storage..."
"$VENV_DIR/bin/python" -m app.worker.preflight

echo
echo "Starting the persistent Whisper worker."
echo "The first run may download the faster-whisper medium model."
echo "Keep this terminal open. Press Ctrl+C to stop the worker."
echo

exec "$VENV_DIR/bin/python" -m app.worker.runner
