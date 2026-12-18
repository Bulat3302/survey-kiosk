#!/bin/sh
# Настройка self-contained Vault на ВМ стойки.
# Выполняется ОДИН раз после init + unseal (см. README, раздел «Секреты в Vault»).
#
# Использование:
#   ./vault-setup.sh <root-токен>
#
# Делает идемпотентно:
#   1. KV v2: secret/survey-kiosk с API_KEY и ADMIN_TOKEN
#   2. Политика survey-kiosk: только чтение одного пути (без wildcard)
#   3. Роль AppRole survey-kiosk: короткие TTL (token_ttl=1h, token_max_ttl=24h)
#   4. Печатает ROLE_ID и одноразовый wrapping-токен SecretID (wrap-TTL 5 минут)

set -e

ROOT_TOKEN="${1:-}"
if [ -z "$ROOT_TOKEN" ]; then
    echo "Использование: $0 <root-токен>" >&2
    echo "Root-токен получен при 'vault operator init' и хранится вне ВМ." >&2
    exit 1
fi

export VAULT_ADDR="${VAULT_ADDR:-http://127.0.0.1:8200}"

v() { vault "$@"; }

# 1. KV v2 + секрет (ключи генерируются здесь и больше нигде не печатаются)
v login -no-print "$ROOT_TOKEN" >/dev/null
v secrets enable -path=secret kv-v2 2>/dev/null || true
v auth enable approle 2>/dev/null || true

API_KEY="$(openssl rand -hex 24)"
ADMIN_TOKEN="$(openssl rand -hex 24)"
DATA_ENC_KEY="$(openssl rand -hex 32)"
v kv put secret/survey-kiosk API_KEY="$API_KEY" ADMIN_TOKEN="$ADMIN_TOKEN" DATA_ENC_KEY="$DATA_ENC_KEY" >/dev/null
echo "[1/4] secret/survey-kiosk: API_KEY, ADMIN_TOKEN и DATA_ENC_KEY созданы"

# 2. Политика: только конкретный путь, без wildcard и без записи
v policy write survey-kiosk - <<'EOF' >/dev/null
path "secret/data/survey-kiosk" {
  capabilities = ["read"]
}
EOF
echo "[2/4] политика survey-kiosk: read только secret/data/survey-kiosk"

# 3. Роль AppRole: короткоживущие токены
v write auth/approle/role/survey-kiosk \
    token_policies=survey-kiosk \
    token_ttl=1h \
    token_max_ttl=24h \
    secret_id_ttl=10m \
    secret_id_num_uses=1 >/dev/null
echo "[3/4] роль AppRole survey-kiosk: token_ttl=1h, token_max_ttl=24h, secret_id одноразовый (10 мин)"

# 4. ROLE_ID и wrapping-токен SecretID
ROLE_ID="$(v read -field=role_id auth/approle/role/survey-kiosk/role-id)"
echo "[4/4] готово"
echo
echo "ROLE_ID (впишите в .env как VAULT_ROLE_ID):"
echo "  $ROLE_ID"
echo
echo "Одноразовый wrapping-токен SecretID (живёт 5 минут, сгорает после unwrap)."
echo "Скопируйте его значение и передайте при деплое:"
echo
WRAP="$(v write -wrap-ttl=300s -f auth/approle/role/survey-kiosk/secret-id \
        | sed -n 's/^wrapping_token:\s*//p')"
echo "  wrapping_token: $WRAP"
echo
echo "Деплой с ним (файл на tmpfs, удаляется сразу):"
echo "  printf 'VAULT_WRAPPING_TOKEN=%s\\n' \"\$WRAP\" > /run/survey-kiosk/wrapped.env"
echo "  chmod 600 /run/survey-kiosk/wrapped.env"
echo "  docker compose --env-file /run/survey-kiosk/wrapped.env up -d --build"
echo "  rm -f /run/survey-kiosk/wrapped.env"
