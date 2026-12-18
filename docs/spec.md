# Параметры ВМ и версии ПО (survey-kiosk)

## Виртуальная машина

- **ОС:** Ubuntu Server 22.04/24.04 LTS (64-бит)
- **Минимальные параметры:** 2 vCPU, 4 ГБ ОЗУ, 20 ГБ диск
- **Сеть:** открыт только порт **443/TCP** (стойка) и **22/TCP** (SSH для администратора); порт 8200 Vault слушает только на 127.0.0.1 и наружу не публикуется
- **Дополнительно:** Docker Engine + Docker Compose v2, права на bind порта 443

## Версии ПО

| Компонент | Образ / версия |
|---|---|
| Docker Engine | 27+ (с Compose v2) |
| nginx | `nginx:alpine` (контейнер `survey-kiosk`) |
| Python | `python:3.11-slim` (контейнер `survey-answers-api`, только стандартная библиотека + openssl) |
| OpenSSL (внутри api) | 3.x (шифрование архива: AES-256-CBC + HMAC-SHA256) |
| Vault | `hashicorp/vault:1.18` (Vault v1.18.x, Raft-хранилище, контейнер `survey-vault`) |
| Браузер стойки | Edge/Chrome (Chromium 120+), режим киоска |

## Порты (итог)

| Порт | Назначение | Доступ |
|---|---|---|
| 443/tcp | стойка + API (nginx → api) | внешний |
| 22/tcp | SSH-администрирование (PAM) | внешний, только админ |
| 8200/tcp | Vault API | только 127.0.0.1 ВМ и Docker-сеть |
| 8201/tcp | Vault cluster (raft) | только Docker-сеть |
