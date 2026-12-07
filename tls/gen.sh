#!/bin/sh
# Подготовка TLS-сертификата для nginx и api.
#
# Запускается один раз перед стартом остальных сервисов.
# 1. Если в ./certs лежит сертификат и ключ — берём их (боевой сертификат).
# 2. Иначе, если в общем томе сертификата ещё нет — генерируем самоподписанный.
#
# Результат всегда: /tls/server.crt и /tls/server.key.
# Один и тот же сертификат используется и для HTTPS стойки (443),
# и для внутренней связи nginx → api (тоже 443).

set -e

SRC="/certs"
DST="/tls"

log() { echo "[tls] $*"; }

mkdir -p "$DST"

find_first() {
    # $1 — предпочтительные имена через пробел, $2 — расширение
    for name in $1; do
        if [ -f "$SRC/$name" ]; then
            echo "$SRC/$name"
            return 0
        fi
    done
    if [ -d "$SRC" ]; then
        for f in "$SRC"/*."$2"; do
            if [ -f "$f" ]; then
                echo "$f"
                return 0
            fi
        done
    fi
    return 1
}

CERT="$(find_first "fullchain.pem server.crt cert.crt" crt || true)"
KEY="$(find_first "privkey.pem server.key cert.key" key || true)"

# 1. Сертификат, выданный организацией
if [ -n "$CERT" ] && [ -n "$KEY" ]; then
    cp "$CERT" "$DST/server.crt"
    cp "$KEY" "$DST/server.key"
    chmod 644 "$DST/server.crt" "$DST/server.key"
    log "используется сертификат $CERT"
    exit 0
fi

# 2. Сертификат уже сгенерирован ранее (том сохраняется между запусками)
if [ -f "$DST/server.crt" ] && [ -f "$DST/server.key" ]; then
    log "сертификат уже подготовлен ($DST/server.crt)"
    exit 0
fi

# 3. Автогенерация самоподписанного сертификата на 10 лет.
#    SAN нужен, чтобы сертификат подходил и для localhost, и для api
#    внутри Docker-сети.
if openssl req -x509 -nodes -newkey rsa:2048 -days 3650 \
        -keyout "$DST/server.key" -out "$DST/server.crt" \
        -subj "/CN=survey-kiosk" \
        -addext "subjectAltName=DNS:localhost,DNS:api,IP:127.0.0.1" 2>/dev/null; then
    log "сгенерирован самоподписанный сертификат (SAN: localhost, api)"
else
    # Старый openssl без -addext
    openssl req -x509 -nodes -newkey rsa:2048 -days 3650 \
        -keyout "$DST/server.key" -out "$DST/server.crt" \
        -subj "/CN=survey-kiosk"
    log "сгенерирован самоподписанный сертификат (без SAN)"
fi

chmod 644 "$DST/server.crt" "$DST/server.key"
log "готово: $DST/server.crt"
