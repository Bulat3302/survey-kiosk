# Развёртывание на сервере (Linux) через MobaXterm

Всё работает в браузере, без десктоп-приложений. **Проект использует только HTTPS на порту 443** — HTTP не слушается нигде.

- **Сервер (Linux)** — Docker-стек: страница стойки (nginx) и приём ответов (Python api). Наружу открыт только порт 443.
- **Компьютер-стойка** — обычный браузер (Chrome/Edge) в полноэкранном режиме открывает `https://<адрес-сервера>/`.
- **Телефоны участников** — сканируют QR и попадают напрямую на опрос на платформе.
- **Сервис опросов** — может присылать анкеты вебхуком на `https://<адрес-сервера>/api/answers`.

## Шаг 1. Подключение к серверу и установка Docker

1. MobaXterm → Session → SSH → укажите адрес сервера, порт (обычно 22) и пользователя → OK.
2. Обновите систему и установите Docker:

```bash
sudo apt update && sudo apt install -y ca-certificates curl
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker $USER
```

3. Выйдите и зайдите по SSH заново (чтобы применилась группа docker), проверьте:

```bash
docker --version && docker compose version
```

### Важно: доступ к Docker Hub

При сборке у нас выяснилось, что Docker Hub из вашей сети недоступен (TLS-таймаут). Решение — одно из двух:

**а) зеркало реестра** (проще в перспективе):

```bash
sudo mkdir -p /etc/docker
echo '{"registry-mirrors": ["https://docker.1ms.run"]}' | sudo tee /etc/docker/daemon.json
sudo systemctl restart docker
```

(Если зеркало `docker.1ms.run` в вашей сети не отвечает — подставьте другое доступное, например `docker.xuanyuan.me` или зеркало вашей организации.)

**б) перенести готовые образы** (они уже скачаны на рабочей Windows-машине):

```bash
# на Windows (PowerShell или CMD):
docker save nginx:alpine python:3.11-slim -o docker-images.tar
```

Затем в MobaXterm перетащите `docker-images.tar` в левую SFTP-панель (загрузится на сервер) и выполните:

```bash
docker load -i ~/docker-images.tar
```

## Шаг 2. Загрузка проекта на сервер

В MobaXterm слева есть SFTP-панель (обзор файлов сервера). Создайте папку `survey-kiosk` и перетащите в неё из проводника Windows **только эти файлы**:

```
index.html
css/  (папка целиком)
js/   (папка целиком)
api/  (папка целиком)
nginx.conf
make-cert.sh
Dockerfile
docker-compose.yml
.dockerignore
.gitignore
```

Каталог `certs/` на сервере создайте сами и положите туда сертификат и ключ организации (`server.crt` + `server.key`) — в архив они не входят. Если готового сертификата нет, создайте самоподписанный: `./make-cert.sh <адрес-сервера>`.

**Не нужны на сервере:** `data/` (создастся сам), тестовые файлы.

Если проект у вас в git — просто `git clone <репозиторий>`.

## Шаг 3. Настройка перед запуском

```bash
cd ~/survey-kiosk
```

1. **Ссылка на опрос** — менять не обязательно: её можно поменять позже на странице настроек `/setting/`. Запасная ссылка лежит в `js/config.js` (`SURVEY_URL`).
2. **Секреты — в Vault, не в `.env`.** На сервере Vault администратор один раз выполняет:

```bash
vault secrets enable -path=secret kv-v2
vault kv put secret/survey-kiosk API_KEY=<ключ> ADMIN_TOKEN=<токен>
#   ключи генерируются: openssl rand -hex 24

vault policy write survey-kiosk - <<'EOF'
path "secret/data/survey-kiosk" {
  capabilities = ["read"]
}
EOF

vault write auth/approle/role/survey-kiosk \
  token_policies=survey-kiosk token_ttl=24h token_max_ttl=720h

vault read -field=role_id auth/approle/role/survey-kiosk/role-id     # → VAULT_ROLE_ID
vault write -f auth/approle/role/survey-kiosk/secret-id              # → VAULT_SECRET_ID
```

На ВМ стойки заполните `.env` только параметрами подключения к Vault:

```bash
cp .env.example .env
nano .env   # VAULT_ADDR, VAULT_ROLE_ID, VAULT_SECRET_ID (secret_id в git не попадает)
```

Если Vault недоступен, контейнер `survey-answers-api` не стартует (fail-closed) и пишет причину в логи — это штатное поведение. Значение `API_KEY` в форме интеграции сервиса опросов должно совпадать с тем, что лежит в Vault; `ADMIN_TOKEN` нужен для входа на `https://<адрес>/setting/`.

3. Порт по умолчанию — **443** (`"443:443"` в `docker-compose.yml`). Если 443 на сервере занят другим сервисом, пробросьте другой внешний порт, например `"8443:443"`, и открывайте `https://<адрес>:8443/`.
4. **Папку данных создайте сами до первого запуска** — иначе её создаст Docker от имени root, и файлы ответов нельзя будет удалить без sudo:

```bash
mkdir -p ~/survey-kiosk/data ~/survey-kiosk/certs
```

Контейнер приёмника работает от обычного пользователя (uid 1000), поэтому созданная вами папка и все будущие файлы ответов принадлежат вам.

5. **Сертификат** — обязателен. Либо от организации:

```bash
cp /путь/к/выданный.crt certs/server.crt
cp /путь/к/выданный.key certs/server.key
chmod 600 certs/server.key
```

Либо самоподписанный на 10 лет (штатный вариант для внутреннего контура):

```bash
chmod +x make-cert.sh
./make-cert.sh 212.22.78.162      # адрес стойки
```

## Шаг 4. Запуск и проверка на сервере

```bash
docker compose up -d --build
docker compose ps
```

Оба контейнера должны быть `healthy`: `survey-kiosk` и `survey-answers-api`.

Проверки:

```bash
docker compose logs survey-kiosk | tail -5             # ошибки сертификата видны здесь
curl -k -s https://localhost/ | head -n 5              # страница стойки
curl -k -s https://localhost/api/last                  # {"ok": true, "ts": ..., "count": N}
curl -k -s https://localhost/_health                   # {"ok": true}
```

Проверить, что HTTP закрыт (должно быть пусто/отказ соединения):

```bash
curl -s --max-time 3 http://localhost/ || echo "HTTP закрыт — так и должно быть"
```

## Шаг 5. Сеть и файрвол

Порт 443 должен быть доступен:

- **с компьютера-стойки** (он в той же сети — обычно достаточно);
- **с сервиса опросов** (если планируется вебхук).

Если на сервере включён `ufw`:

```bash
sudo ufw allow 443/tcp
```

## Шаг 6. Форма интеграции у сервиса опросов

| Поле | Значение |
|---|---|
| Название | любое, например «Стойка опроса» |
| URL | `https://<адрес-сервера>/api/answers` |
| API ключ | значение `API_KEY` из Vault (путь `secret/survey-kiosk`) |

Сервис будет присылать анкеты POST-запросом; наш приёмник принимает ключ **только из заголовков** `X-API-Key` или `Authorization: Bearer` — передача ключа в URL или в теле запроса отключена намеренно (токены в query-строке попадают в логи прокси).

> С **самоподписанным** сертификатом вебхук не заработает: платформа не доверяет такому сертификату и не сможет установить соединение. Основной сценарий (стойка → платформа) от этого не зависит.

## Шаг 7. Компьютер-стойка (браузер)

1. Chrome или Edge: откройте `https://<адрес-сервера>/`, нажмите F11 (полный экран).
2. **Импортируйте сертификат в доверенные** (один раз, от администратора), иначе браузер будет показывать предупреждение:

```bat
certutil -addstore -f "ROOT" server.crt
```

Альтернатива — запуск браузера с `--ignore-certificate-errors` (см. ниже).
3. Опрос уже встроен в левую половину страницы (наша копия, вопросы подтягиваются из платформы). После отправки ответы уходят в настоящую форму платформы, копия сохраняется на сервере, а форма сбрасывается к пустой для следующего участника.
4. Телефоны: участники сканируют QR и попадают на официальный опрос напрямую.

## Шаг 7.1. Киоск-режим: экран не должен гаснуть

Страница сама удерживает экран включённым (`js/wakelock.js`), но это не отменяет настройки операционной системы — их нужно выполнить один раз на терминале.

**Как работает удержание:**

1. Основной способ — `navigator.wakeLock.request('screen')`. Лок запрашивается при загрузке и автоматически перезапрашивается при возврате вкладки в видимое состояние, событии `release`, возврате фокуса в окно и смене полноэкранного режима. Дополнительно раз в 20 секунд идёт проверка: если лок потерян — он запрашивается снова. Так как сайт открывается по HTTPS, API доступен без дополнительных флагов.
2. Если Wake Lock недоступен (Firefox, старые Chromium) или браузер отказал — запускается невидимое беззвучное зацикленное видео: пока оно играет, Chromium не даёт экрану погаснуть. При скрытии вкладки видео ставится на паузу, при возврате — возобновляется.
3. В консоли видно, каким способом удерживается экран и почему способ недоступен.

**Проверка состояния на экране.** Откройте страницу с параметром `?debug=1` — в правом нижнем углу появится индикатор `screen: wake-lock` / `screen: video-fallback` / `screen: none`.

**Настройка Windows (обязательно, выполнить от администратора):**

```bat
powercfg /change monitor-timeout-ac 0
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
```

Отключите хранитель экрана: Параметры → Персонализация → Экран блокировки → Хранитель экрана → «(нет)» и снимите галочку «Начинать с экрана входа в систему». Также отключите блокировку экрана по таймауту (Параметры → Учётные записи → Варианты входа).

**Запуск браузера в киоск-режиме.** Создайте на рабочем столе ярлык (подставьте свой адрес):

```bat
"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --user-data-dir=C:\survey-kiosk-edge --ignore-certificate-errors --no-first-run --no-default-browser-check --kiosk https://212.22.78.162/
```

- `--ignore-certificate-errors` нужен только для самоподписанного сертификата; если сертификат импортирован в доверенные, флаг можно убрать (шифрование сохраняется в любом случае);
- `--user-data-dir` создаёт отдельный профиль `C:\survey-kiosk-edge` — основной профиль не затрагивается;
- путь к браузеру проверьте на своей машине: 32-битная установка — `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`, 64-битная — `C:\Program Files\Microsoft\Edge\Application\msedge.exe`.

Для Chrome аналог: `"C:\Program Files\Google\Chrome\Application\chrome.exe"` с теми же параметрами. Выход из киоска — Alt+F4. Полезно добавить `--noerrdialogs --disable-session-crashed-bubble --disable-infobars`.

Если браузер блокирует автозапуск видео, фолбэк включится после первого касания/клика по странице.

### Как работает HTTPS

HTTP не слушается вообще — только 443. Каталог `certs/` монтируется в оба контейнера:

- `certs/server.crt` — сертификат, `certs/server.key` — ключ;
- один и тот же файл используется для внешнего HTTPS и для связи nginx → api внутри Docker-сети;
- если файлов нет, nginx не стартует (`cannot load certificate`, видно в `docker compose logs survey-kiosk`).

**Замена сертификата:**

```bash
cd /opt/survey-kiosk
cp /путь/к/new.crt certs/server.crt
cp /путь/к/new.key certs/server.key
chmod 600 certs/server.key
docker compose up -d
```

## Шаг 8. Проверка приёма ответов

```bash
curl -k -X POST "https://<адрес-сервера>/api/answers" \
  -H "X-API-Key: КЛЮЧ_ИЗ_ENV" -d '{"test": true}'
tail ~/survey-kiosk/data/answers.jsonl
```

Ответ 200 и новая строка в файле — приём работает. Неверный ключ вернёт 401.

## Обновление и остановка

```bash
cd ~/survey-kiosk
docker compose up -d --build   # после правок (config.js, docker-compose.yml и т.п.)
docker compose down            # остановить
docker compose logs -f         # логи
```

## Частые вопросы

- **Браузер пишет «Ваше подключение не защищено»** — это самоподписанный сертификат. Импортируйте `server.crt` в доверенные (шаг 7) или используйте `--ignore-certificate-errors`.
- **`nginx: cannot load certificate`** — нет `certs/server.crt`/`server.key` или неверные имена. Создайте сертификат (`./make-cert.sh`) и выполните `docker compose up -d`.
- **Порт 443 занят** — в `docker-compose.yml` замените `"443:443"` на `"8443:443"` и открывайте `https://<адрес>:8443/`.
- **Ответы не приходят** — проверьте: адрес и ключ в форме интеграции, доступность порта 443 с сервиса опросов, логи (`docker compose logs api`).
- **«Permission denied» при удалении `data/answers.jsonl`** — старые файлы были созданы контейнером от имени root: `sudo rm -rf ~/survey-kiosk/data` или `sudo chown -R $USER:$USER ~/survey-kiosk/data`.
- **После правок страница не обновилась** — обновите версию ассетов в `index.html` (параметр `?v=` у подключений css/js) и пересоберите.
