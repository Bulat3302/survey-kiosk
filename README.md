# Стойка опросов (survey-kiosk)

Терминал для опросов: слева — опрос, справа — QR-код для прохождения с телефона. Только HTTPS, порт 443.

## Требования

- Linux-сервер: Docker Engine и Docker Compose v2;
- сертификат выдаёт внутренний контур — файлы кладутся в `certs/server.crt` и `certs/server.key`.

## Запуск

### 1. Скачать проект

```bash
git clone https://github.com/Bulat3302/survey-kiosk.git
cd survey-kiosk
mkdir -p data certs
```

### 2. Vault — настройка один раз

```bash
mkdir -p vault-data && sudo chown -R 100:1000 vault-data
docker compose up -d vault
docker exec -it survey-vault vault operator init
# → 5 unseal-ключей и root-токен. СОХРАНИТЕ ИХ ВНЕ ВМ — без них Vault
#   не распечатать после перезагрузки сервера.

docker exec -it survey-vault vault operator unseal   # 3 раза, разными ключами
docker exec -it survey-vault vault status            # Sealed: false

./vault-setup.sh <root-токен>
# → печатает ROLE_ID и одноразовый wrapping-токен (живёт 5 минут)
```

### 3. Файл `.env`

```bash
cp .env.example .env
nano .env    # VAULT_ADDR=http://vault:8200 (пока нет сертификата), VAULT_ROLE_ID=<из шага 2>
```

### 4. Запуск

Wrapping-токен передаётся только в момент запуска:

```bash
mkdir -p /run/survey-kiosk
printf 'VAULT_WRAPPING_TOKEN=%s\n' "$WRAP" > /run/survey-kiosk/wrapped.env
chmod 600 /run/survey-kiosk/wrapped.env
docker compose --env-file /run/survey-kiosk/wrapped.env up -d --build
rm -f /run/survey-kiosk/wrapped.env
```

Если Docker Hub недоступен — настройте зеркало реестра или перенесите образы `nginx:alpine`, `python:3.11-slim`, `hashicorp/vault:1.18` через `docker load` (см. [DEPLOY.md](DEPLOY.md)).

**После перезагрузки ВМ:** Vault запечатан — `docker exec -it survey-vault vault operator unseal` (3 ключа), затем `docker compose restart api`.

### 5. Проверить

```bash
docker compose ps                     # survey-kiosk и survey-answers-api = healthy
curl -k https://localhost/ | head -5  # страница стойки
curl -k https://localhost/api/last    # {"ok": true, ...}
```

- стойка: `https://<адрес-сервера>/`
- настройки: `https://<адрес-сервера>/setting/` (вход по `ADMIN_TOKEN` из Vault)

## Смена формы опроса

Открыть `https://<адрес-сервера>/setting/`, ввести `ADMIN_TOKEN`, вставить ссылку на форму, нажать «Проверить и применить».

## Обновление и остановка

```bash
git pull                     # новая версия
docker compose up -d --build

docker compose down          # остановить
docker compose logs -f       # логи
```

## Частые проблемы

- **api не стартует: `Vault: не удалось получить секреты`** — Vault запечатан (`vault status`), роль не настроена (`./vault-setup.sh`) или wrapping-токен истёк (5 минут — запросите новый).
- **Порт 443 занят** — в `docker-compose.yml` заменить `"443:443"` на `"8443:443"`, открывать `https://<адрес>:8443/`.
