#!/bin/sh
# Генерация самоподписанного сертификата для стойки.
# Выполняется на сервере (или локально) — не в контейнере.
#
# Использование:
#   ./make-cert.sh                      # CN=survey-kiosk, SAN: localhost, 127.0.0.1
#   ./make-cert.sh 212.22.78.162        # CN и SAN = адрес стойки
#
# Результат: certs/server.crt и certs/server.key (нужные имена для nginx).

set -e

ADDR="${1:-}"
mkdir -p certs

if [ -n "$ADDR" ]; then
    CN="$ADDR"
    case "$ADDR" in
        # не только цифры и точки — значит имя хоста
        *[!0-9.]*) SAN="DNS:localhost,DNS:$ADDR,IP:127.0.0.1" ;;
        *)         SAN="DNS:localhost,IP:127.0.0.1,IP:$ADDR" ;;
    esac
else
    CN="survey-kiosk"
    SAN="DNS:localhost,IP:127.0.0.1"
fi

openssl req -x509 -nodes -newkey rsa:2048 -days 3650 \
    -keyout certs/server.key -out certs/server.crt \
    -subj "/CN=$CN" \
    -addext "subjectAltName=$SAN"

chmod 600 certs/server.key

echo "Готово: certs/server.crt и certs/server.key"
echo "Проверка: openssl x509 -in certs/server.crt -noout -subject -ext subjectAltName"
