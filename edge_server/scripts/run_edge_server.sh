#!/usr/bin/env bash
# 启动 Edge Server：从仓库根目录的 .env 注入凭据。
# 配置文件里只保留占位符，真实值不进入仓库：
#   AMR_MQTT_PASSWORD   —— 本地 broker（Edge <-> AMR）密码
#   CLOUD_ENROLL_TOKEN  —— 仅首次 enroll 用；cloud.enable=true 时才需要
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

if [[ ! -f "$PROJECT_ROOT/.env" ]]; then
    echo "[edge] missing .env, run: cp .env.example .env and set AMR_MQTT_PASSWORD" >&2
    exit 1
fi

set -a
# shellcheck disable=SC1091
source "$PROJECT_ROOT/.env"
set +a

# 本地 broker（Edge <-> AMR）密码若为空或仍是模板值，Edge 会把它通过
# bootstrap 下发给 amr_agent，导致 AMR 报 CONNACK return code 4。
# 这里直接拒绝启动，避免"Edge 看似正常、AMR 连不上"的隐蔽故障。
AMR_PW="${AMR_MQTT_PASSWORD:-}"
if [[ -z "$AMR_PW" || "$AMR_PW" == "__CHANGE_ME__" ]]; then
    echo "[edge] AMR_MQTT_PASSWORD is empty or still __CHANGE_ME__." >&2
    echo "[edge] fix once with: bash edge_server/scripts/setup_local_broker.sh" >&2
    exit 1
fi

exec "$PROJECT_ROOT/edge_server/bin/edge_server" "$@"
