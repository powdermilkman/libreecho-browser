#!/usr/bin/env bash
# Starts the trainer on 8789 (LAN, for Echos and satellites) and the ingress
# proxy on 8099 (the sidebar). If either stops, the add-on stops.
set -euo pipefail

opt() {
    python3 -c 'import json,sys; v=json.load(open("/data/options.json")).get(sys.argv[1]); print("" if v is None else v)' "$1" 2>/dev/null || true
}

# Links the trainer hands to Echos must use Home Assistant's LAN address, not
# the container's. Ask the Supervisor for it unless one is set.
PUBLIC_URL="$(opt public_url)"
if [ -z "$PUBLIC_URL" ] && [ -n "${SUPERVISOR_TOKEN:-}" ]; then
    HOST_IP="$(curl -fsS -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" http://supervisor/network/info 2>/dev/null \
        | python3 -c '
import json, sys
data = json.load(sys.stdin).get("data", {})
for iface in data.get("interfaces", []):
    if iface.get("primary") and iface.get("ipv4", {}).get("address"):
        print(iface["ipv4"]["address"][0].split("/")[0]); break
' 2>/dev/null || true)"
    [ -n "$HOST_IP" ] && PUBLIC_URL="http://${HOST_IP}:8789"
fi
if [ -n "$PUBLIC_URL" ]; then
    export REC_PUBLIC_BASE_URL="${PUBLIC_URL%/}"
    echo "Trainer address for Echos and satellites: ${REC_PUBLIC_BASE_URL}"
fi

HF="$(opt hf_token)"
[ -n "$HF" ] && export HF_TOKEN="$HF"

# Default voice source for new words. Qwen and Pocket voices are slow on a
# CPU; Piper alone keeps a run to hours rather than days.
VOICES="$(opt voices)"
export MWW_TTS_MODE="${VOICES:-piper}"

export DATA_DIR=/data REC_HOST=0.0.0.0 REC_PORT=8789
# There is never a GPU here; keep TensorFlow and PyTorch from looking for one.
export CUDA_VISIBLE_DEVICES=-1

PRIORITY=()
if [ "$(opt low_priority)" != "False" ]; then
    # Training takes every core it can get; let Home Assistant go first.
    PRIORITY=(nice -n 15 ionice -c 3)
fi

nginx -g 'daemon off;' &
"${PRIORITY[@]}" /root/mww-scripts/run.sh &

wait -n
echo "The trainer or its sidebar proxy stopped; stopping the add-on." >&2
exit 1
