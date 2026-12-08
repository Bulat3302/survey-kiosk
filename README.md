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

### 3. Секреты в Vault

Секреты не лежат в `.env` — они в HashiCorp Vault. На сервере Vault администратор один раз выполняет:

```bash
vault secrets enable -path=secret kv-v2
vault kv put secret/survey-kiosk API_KEY=<ключ> ADMIN_TOKEN=<токен>

vault policy write survey-kiosk - <<'EOF'
path "secret/data/survey-kiosk" {
  capabilities = ["read"]
}
EOF

vault write auth/approle/role/survey-kiosk \
  token_policies=survey-kiosk token_ttl=24h token_max_ttl=720h

vault read -field=role_id auth/approle/role/survey-kiosk/role-id   # → VAULT_ROLE_ID
vault write -f auth/approle/role/survey-kiosk/secret-id            # → VAULT_SECRET_ID
```

Затем на ВМ стойки заполните `.env` параметрами подключения к Vault:

```bash
cp .env.example .env
nano .env     # VAULT_ADDR, VAULT_ROLE_ID, VAULT_SECRET_ID
```

`VAULT_SECRET_ID` — секрет развёртывания: передаётся при деплое, в git не попадает.

### 4. Запустить

```bash
docker compose up -d --build
docker compose ps
```

Оба контейнера (`survey-kiosk`, `survey-answers-api`) должны перейти в `healthy`. Если Docker Hub недоступен (ошибки TLS/таймауты) — настройте зеркало реестра или перенесите образы вручную, см. [DEPLOY.md](DEPLOY.md).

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
- **`survey-answers-api` не стартует, в логах `Vault: не удалось получить секреты`** — проверьте `VAULT_ADDR`, `VAULT_ROLE_ID`, `VAULT_SECRET_ID` в `.env` и доступность Vault. Без Vault сервис намеренно не поднимается.
- **nginx пишет `cannot load certificate`** — нет `certs/server.crt` и `certs/server.key` (см. шаг 2).
- **Порт 443 занят** — в `docker-compose.yml` замените `"443:443"` на `"8443:443"` и открывайте `https://<адрес>:8443/`.
- **После правок страница старая** — обновите `?v=` у подключений css/js в `index.html` и пересоберите.
