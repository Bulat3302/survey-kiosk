# Стойка опросов (survey-kiosk)

Терминал для прохождения опросов: слева — сам опрос (ответы уходят в настоящую форму платформы), справа — QR-код, чтобы опрос можно было пройти с телефона. Всё работает в браузере, только по HTTPS на порту 443.

## Требования

- сервер с Linux, Docker Engine и Docker Compose v2;
- доступ с сервера к `forms.hr.alabuga.digital` (HTTPS/443);
- сертификат `server.crt` + ключ `server.key` (от организации либо самоподписанный);
- Vault (HashiCorp) с секретами `API_KEY` и `ADMIN_TOKEN`.

## Запуск

### 1. Скачать проект

```bash
git clone https://github.com/Bulat3302/survey-kiosk.git
cd survey-kiosk
```

### 2. Подготовить каталоги и сертификат

```bash
mkdir -p data certs
cp /путь/к/выданный.crt certs/server.crt
cp /путь/к/выданный.key  certs/server.key
chmod 600 certs/server.key
```

Готового сертификата нет — создайте самоподписанный (штатно для внутреннего контура):

```bash
./make-cert.sh 212.22.78.162    # адрес стойки; без аргумента — CN=survey-kiosk
```

### 3. Vault (секреты)

Секреты (`API_KEY`, `ADMIN_TOKEN`) хранятся в **self-contained Vault на этой же ВМ** — отдельная ВМ и внешние KMS/HSM недоступны, риск зафиксирован в [docs/adr/0001-self-contained-vault.md](docs/adr/0001-self-contained-vault.md).

**3.1. Первый запуск Vault: init и unseal**

```bash
docker compose up -d vault
docker exec -it survey-vault vault operator init
# → 5 unseal-ключей и root-токен. СОХРАНИТЕ ИХ ВНЕ ВМ (это единственный
#   способ распечатать Vault после перезагрузки сервера)

docker exec -it survey-vault vault operator unseal   # повторить 3 раза,
                                                     # разными ключами
docker exec -it survey-vault vault status            # Sealed: false
```

**3.2. Настройка секретов, политики и роли (один раз):**

```bash
./vault-setup.sh <root-токен>
```

Скрипт создаёт KV-секрет `secret/survey-kiosk` (ключи генерируются сами), политику `survey-kiosk` (только чтение одного пути, без wildcard), роль AppRole (`token_ttl=1h`, `token_max_ttl=24h`) и печатает `ROLE_ID` + **одноразовый wrapping-токен SecretID** (живёт 5 минут).

**3.3. `.env` и деплой:**

```bash
cp .env.example .env
nano .env   # VAULT_ADDR=https://vault:8200, VAULT_ROLE_ID=<из шага 3.2>
```

Wrapping-токен передаётся только в момент запуска, через tmpfs-файл, который сразу удаляется:

```bash
mkdir -p /run/survey-kiosk
printf 'VAULT_WRAPPING_TOKEN=%s\n' "$WRAP" > /run/survey-kiosk/wrapped.env
chmod 600 /run/survey-kiosk/wrapped.env
docker compose --env-file /run/survey-kiosk/wrapped.env up -d --build
rm -f /run/survey-kiosk/wrapped.env
```

Приложение при старте: unwrap SecretID → логин по AppRole → читает секрет → хранит только SHA-256-образы, токен продлевает фоново, при 403 делает повторный логин. Vault недоступен → api ждёт до 5 минут, затем завершается (fail-closed).

**После перезагрузки ВМ** Vault запечатан: `docker exec -it survey-vault vault operator unseal` (3 ключа), затем `docker compose restart api`.

> Локальная разработка без Vault: `docker compose up -d survey-kiosk api` (без vault) и задать `API_KEY`/`ADMIN_TOKEN` в окружении — dev-фолбэк.

### 4. Запустить

```bash
docker compose up -d --build
docker compose ps
```

Контейнеры `survey-kiosk` и `survey-answers-api` должны перейти в `healthy` (Vault после первого запуска нужно инициализировать и распечатать — см. шаг 3). Если Docker Hub недоступен (ошибки TLS/таймауты) — настройте зеркало реестра или перенесите образы вручную (`nginx:alpine`, `python:3.11-slim`, `hashicorp/vault:1.18`), см. [DEPLOY.md](DEPLOY.md).

### 5. Проверить

```bash
curl -k https://localhost/ | head -5          # страница стойки
curl -k https://localhost/api/last            # {"ok": true, "ts": ..., "count": N}
```

- стойка: `https://<адрес-сервера>/`
- настройки: `https://<адрес-сервера>/setting/` (вход по `ADMIN_TOKEN`)

## Компьютер-стойка (киоск)

Один раз на терминале выполните от администратора (чтобы Windows не гасил экран):

```bat
powercfg /change monitor-timeout-ac 0
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

Ярлык на рабочем столе (подставьте свой адрес):

```bat
"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --user-data-dir=C:\survey-kiosk-edge --ignore-certificate-errors --no-first-run --no-default-browser-check --kiosk https://<адрес-сервера>/
```

`--ignore-certificate-errors` нужен только для самоподписанного сертификата. Если импортировать сертификат в доверенные, флаг можно убрать:

```bat
certutil -addstore -f "ROOT" server.crt
```

Страница открыта по HTTPS, поэтому удержание экрана (Wake Lock) работает само.

## Смена формы опроса

Открыть `https://<адрес-сервера>/setting/`, ввести `ADMIN_TOKEN`, вставить ссылку на новую форму, нажать «Проверить и применить». Ссылка проверяется на платформе, опрос и QR переключаются вместе; настройка сохраняется в `data/config.json`.

## Обновление и остановка

```bash
git pull                          # забрать новую версию
docker compose up -d --build      # пересобрать и запустить

docker compose down               # остановить
docker compose logs -f            # смотреть логи
```

## Частые проблемы

- **Браузер пишет «Ваше подключение не защищено»** — самоподписанный сертификат: импортируйте его в доверенные (`certutil -addstore -f "ROOT" server.crt`) или оставьте флаг `--ignore-certificate-errors`.
- **`survey-answers-api` не стартует, в логах `Vault: не удалось получить секреты`** — проверьте, что Vault распечатан (`docker exec -it survey-vault vault status`, поле `Sealed: false`), роль AppRole настроена (`./vault-setup.sh`), а wrapping-токен свежий (живёт 5 минут — при неудачном запуске запросите новый). Без секретов сервис намеренно не поднимается.
- **После перезагрузки ВМ api не поднялся** — Vault запечатан: `docker exec -it survey-vault vault operator unseal` (3 раза разными ключами), затем `docker compose restart api`.
- **nginx пишет `cannot load certificate`** — нет `certs/server.crt` и `certs/server.key` (см. шаг 2).
- **Порт 443 занят** — в `docker-compose.yml` замените `"443:443"` на `"8443:443"` и открывайте `https://<адрес>:8443/`.
- **После правок страница старая** — обновите `?v=` у подключений css/js в `index.html` и пересоберите.
