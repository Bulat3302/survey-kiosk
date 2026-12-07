#!/bin/sh
# Автоматическое включение HTTPS.
#
# Скрипт выполняется до старта nginx. Если в /etc/nginx/certs лежат
# сертификат и ключ — поднимается HTTPS (443) и HTTP (80) начинает
# перенаправлять на него. Если файлов нет — работает обычный HTTP,
# поэтому проект можно запускать и без сертификата.
#
# Поддерживаемые имена файлов в ./certs:
#   сертификат: fullchain.pem | server.crt | cert.crt | любой *.crt
#   ключ:       privkey.pem   | server.key | cert.key | любой *.key
#
# Переменные окружения:
#   HTTPS_PORT — внешний порт HTTPS для редиректа (по умолчанию пусто,
#                то есть стандартный 443; если проброшен 8443 — задайте 8443)

set -e

CERT_DIR="/etc/nginx/certs"
CONF="/etc/nginx/conf.d/default.conf"
HTTP_CONF="/etc/nginx/nginx.http.conf"

log() { echo "[tls] $*"; }

find_first() {
    # $1 — список предпочтительных имён, $2 — расширение для поиска
    for name in $1; do
        if [ -f "$CERT_DIR/$name" ]; then
            echo "$CERT_DIR/$name"
            return 0
        fi
    done
    for f in "$CERT_DIR"/*."$2"; do
        if [ -f "$f" ]; then
            echo "$f"
            return 0
        fi
    done
    return 1
}

write_http() {
    cp "$HTTP_CONF" "$CONF"
}

write_https() {
    cert="$1"
    key="$2"
    port_suffix=""
    if [ -n "${HTTPS_PORT:-}" ]; then
        port_suffix=":${HTTPS_PORT}"
    fi

    cat > "$CONF" <<EOF
# Сгенерировано автоматически при старте контейнера (HTTPS включён)

server {
    listen 80;
    listen [::]:80;
    server_name _;

    # Служебная проверка живости — без редиректа, чтобы работал healthcheck
    location = /_health {
        proxy_pass http://api:3000/health;
        access_log off;
    }

    location / {
        return 301 https://\$host${port_suffix}\$request_uri;
    }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name _;
    charset utf-8;

    ssl_certificate     ${cert};
    ssl_certificate_key ${key};
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    root /usr/share/nginx/html;
    index index.html;

    location /api/ {
        proxy_pass http://api:3000/;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
    }

    location / {
        try_files \$uri \$uri/ =404;
        add_header Cache-Control "no-cache";
    }
}
EOF
}

CERT="$(find_first "fullchain.pem server.crt cert.crt" crt || true)"
KEY="$(find_first "privkey.pem server.key cert.key" key || true)"

if [ -n "$CERT" ] && [ -n "$KEY" ]; then
    write_https "$CERT" "$KEY"
    if nginx -t >/tmp/nginx-tls-check.log 2>&1; then
        log "HTTPS включён: сертификат $CERT, ключ $KEY"
    else
        log "ВНИМАНИЕ: сертификат не подошёл, остаёмся на HTTP"
        sed 's/^/    /' /tmp/nginx-tls-check.log
        write_http
    fi
else
    write_http
    log "HTTPS выключен: в $CERT_DIR нет сертификата (.crt) и ключа (.key). Работаем по HTTP."
fi
