# Приём ответов от сервиса опросов (вебхук).
#
# Сервис опросов присылает заполненные анкеты POST-запросом.
# Ключ принимается из: заголовка X-API-Key, заголовка
# Authorization: Bearer, параметра ?key= или полей key / api_key
# в теле запроса. Принятые анкеты дописываются построчно
# в /data/answers.jsonl. Только стандартная библиотека.

import atexit
import ctypes
import hashlib
import hmac
import json
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("PORT", "443"))
# HTTPS: сертификат монтируется из ./certs (certs/server.crt + server.key).
# Если файлов нет — сервер поднимется по HTTP (только для отладки вне compose).
TLS_CERT = os.environ.get("TLS_CERT", "")
TLS_KEY = os.environ.get("TLS_KEY", "")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
DATA_FILE = os.path.join(DATA_DIR, "answers.jsonl")

# Платформа опросов: адрес API и id формы, которую мы показываем
FORMS_API = os.environ.get("FORMS_API_BASE", "https://forms.hr.alabuga.digital/api")
FORM_UUID = os.environ.get("FORM_UUID", "ffca186d-804c-4245-874c-434581a59d96")

# --- Vault: self-contained на этой же ВМ (см. docs/adr/0001-self-contained-vault.md) ---
VAULT_ADDR = os.environ.get("VAULT_ADDR", "").rstrip("/")
VAULT_ROLE_ID = os.environ.get("VAULT_ROLE_ID", "")
# Одноразовый wrapping-токен SecretID: доставляется доверенным процессом
# развёртывания (tmpfs-файл 0600, удаляется сразу), живёт минуты и сгорает
# после unwrap. В git и постоянные файлы не попадает.
VAULT_WRAPPING_TOKEN = os.environ.get("VAULT_WRAPPING_TOKEN", "")
# Только локальная разработка (в проде SecretID в env запрещён — см. ADR)
VAULT_SECRET_ID_DEV = os.environ.get("VAULT_SECRET_ID", "")
VAULT_SECRET_PATH = os.environ.get("VAULT_SECRET_PATH", "secret/data/survey-kiosk")
# Внутренний контур: Vault с самоподписанным сертификатом
VAULT_INSECURE = os.environ.get("VAULT_INSECURE", "1") == "1"
VAULT_TIMEOUT = float(os.environ.get("VAULT_TIMEOUT", "10"))
# Интервал продления токена Vault, секунд
VAULT_RENEW_INTERVAL = int(os.environ.get("VAULT_RENEW_INTERVAL", "300"))
# Попытки подключения к Vault при старте (пока его не распечатают)
VAULT_STARTUP_RETRIES = int(os.environ.get("VAULT_STARTUP_RETRIES", "30"))
VAULT_STARTUP_RETRY_DELAY = int(os.environ.get("VAULT_STARTUP_RETRY_DELAY", "10"))

# --- Шифрование архива ответов: AES-256-CBC + HMAC-SHA256 ---
# Ключ DATA_ENC_KEY берётся из Vault (обязателен в контуре) либо из
# окружения (dev-фолбэк). Ключ никогда не попадает в аргументы процессов:
# openssl получает его через переменную окружения env:SK_ENC_PASS.
DATA_ENC_KEY_DEV = os.environ.get("DATA_ENC_KEY", "")
_ENC = {"pass": None, "hmac": None}  # заполняется в load_secrets()

CONFIG_FILE = os.path.join(DATA_DIR, "config.json")

# Секреты в открытом виде в глобальных переменных НЕ хранятся:
# здесь только SHA-256-образы, с которыми сверяется каждый запрос.
API_KEY_HASH = ""
ADMIN_TOKEN_HASH = ""


def extract_key(path, headers, body):
    # Ключ принимается ТОЛЬКО из заголовков — не из URL и не из тела:
    # токен в query-строке попадает в логи прокси и историю браузера.
    for name in ("X-Api-Key", "X-API-Key"):
        if headers.get(name):
            return headers[name]

    auth = headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:]
    return ""


def safe_equal(a, b):
    return hmac.compare_digest(str(a), str(b))


def extract_admin_token(path, headers, body):
    # Токен администратора — только из заголовков (не из URL).
    for name in ("X-Admin-Token", "X-Admin-Key"):
        if headers.get(name):
            return headers[name]
    auth = headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:]
    return ""


UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def default_form_url():
    origin = FORMS_API
    if origin.endswith("/api"):
        origin = origin[:-4]
    return f"{origin}/forms/{FORM_UUID}/pass"


def load_config():
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        cfg = {}
    return {
        "uuid": cfg.get("uuid") or FORM_UUID,
        "form_url": cfg.get("form_url") or default_form_url(),
    }


def save_config(form_url, uuid):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"form_url": form_url, "uuid": uuid}, f, ensure_ascii=False)


# ================= Vault =================

class SecureBuf:
    """Секрет в ctypes-буфере: mlock, нуление и munlock при уничтожении.

    Не защищает от root-доступа, hardware-атак и side-channel, но снижает
    риск утечки через swap, core dump и долгое пребывание секрета в памяти.
    """

    def __init__(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        self._n = len(data)
        self._buf = ctypes.create_string_buffer(data, self._n)
        self._locked = False
        self._libc = None
        try:
            libc = ctypes.CDLL("libc.so.6", use_errno=True)
            if libc.mlock(ctypes.addressof(self._buf), self._n) == 0:
                self._locked = True
                self._libc = libc
        except Exception:
            pass

    @property
    def value(self):
        return self._buf.raw[: self._n]

    def destroy(self):
        try:
            ctypes.memset(self._buf, 0, self._n)
            if self._locked:
                self._libc.munlock(ctypes.addressof(self._buf), self._n)
        except Exception:
            pass
        self._buf = None


def _hash_secret(value):
    """SHA-256-образ секрета: в памяти живёт только он, не сам секрет."""
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


# ================= Шифрование архива (AES-256-CBC + HMAC-SHA256) =================

_ENC_CMD = ["openssl", "enc", "-aes-256-cbc", "-a", "-A", "-salt",
            "-pbkdf2", "-iter", "100000", "-pass", "env:SK_ENC_PASS"]
_DEC_CMD = ["openssl", "enc", "-d", "-aes-256-cbc", "-a", "-A",
            "-pbkdf2", "-iter", "100000", "-pass", "env:SK_ENC_PASS"]


def _openssl(args, data):
    # Ключ передаётся только через окружение дочернего процесса
    # (env:SK_ENC_PASS) — в argv и в логи он не попадает.
    env = dict(os.environ)
    env["SK_ENC_PASS"] = _ENC["pass"]
    proc = subprocess.run(args, input=data, capture_output=True, env=env, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError("openssl: " + proc.stderr.decode("utf-8", "replace")[:200])
    return proc.stdout


def seal_text(plaintext):
    """plaintext -> 'base64:hexhmac' (шифрование + контроль целостности)."""
    if _ENC["pass"] is None:
        return None  # dev без DATA_ENC_KEY — пишем как есть (WARN в load_secrets)
    ct = _openssl(_ENC_CMD, plaintext.encode("utf-8")).decode("ascii").strip()
    mac = hmac.new(_ENC["hmac"], ct.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{ct}:{mac}"


def open_text(sealed):
    """'base64:hexhmac' -> plaintext; расхождение HMAC — отказ."""
    ct, mac = sealed.rsplit(":", 1)
    want = hmac.new(_ENC["hmac"], ct.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, want):
        raise ValueError("archive record: HMAC mismatch")
    return _openssl(_DEC_CMD, ct.encode("ascii")).decode("utf-8")


def _vault_request(method, path, token=None, body=None):
    """Запрос к Vault API. Возвращает разобранный JSON-ответ."""
    url = f"{VAULT_ADDR}/v1/{path.lstrip('/')}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Vault-Token", token)
    kwargs = {"timeout": VAULT_TIMEOUT}
    if VAULT_INSECURE:
        kwargs["context"] = ssl._create_unverified_context()
    with urllib.request.urlopen(req, **kwargs) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _authed_vault_request(state, method, path, body=None):
    """Авторизованный запрос. 403 — сигнал истёкшего токена: один повторный
    вход по AppRole и повтор операции (не падение процесса)."""
    try:
        return _vault_request(method, path, token=state["token"], body=body)
    except urllib.error.HTTPError as e:
        if e.code != 403:
            raise
        state["token"] = vault_login(state["secret_id"])
        return _vault_request(method, path, token=state["token"], body=body)


def vault_unwrap_secret_id(wrapping_token):
    """Разворачивает wrapping-токен в SecretID. Токен одноразовый: сгорает."""
    resp = _vault_request("POST", "sys/wrapping/unwrap", token=wrapping_token)
    return (resp.get("data") or {}).get("secret_id") or ""


def vault_login(secret_id):
    """AppRole: role_id + secret_id → клиентский токен с коротким TTL."""
    resp = _vault_request("POST", "auth/approle/login", body={
        "role_id": VAULT_ROLE_ID,
        "secret_id": secret_id,
    })
    return (resp.get("auth") or {}).get("client_token") or ""


def _renew_loop(state):
    """Фон: продление токена до истечения; при 403/ошибке — полный
    повторный вход по AppRole (SecretID держится в SecureBuf до конца
    работы процесса и нулится при завершении)."""
    while True:
        time.sleep(VAULT_RENEW_INTERVAL)
        try:
            resp = _authed_vault_request(state, "POST", "auth/token/renew-self")
            state["token"] = (resp.get("auth") or {}).get("client_token") or state["token"]
        except Exception:
            try:
                state["token"] = vault_login(state["secret_id"].value.decode("utf-8"))
            except Exception:
                pass


def _init_enc(passphrase):
    """Инициализация шифрования архива. Ключ держим в памяти процесса,
    в файлы/логи/argv не пишем."""
    if not passphrase:
        print("WARN: DATA_ENC_KEY не задан — архив ответов НЕ шифруется (только dev)",
              flush=True)
        return
    _ENC["pass"] = passphrase
    _ENC["hmac"] = hmac.new(passphrase.encode("ascii"),
                            b"survey-archive-hmac-v1", hashlib.sha256).digest()


def load_secrets():
    """Возвращает (hash(API_KEY), hash(ADMIN_TOKEN)).

    Контур: wrapped SecretID → unwrap → login → чтение KV → SHA-256-образы.
    Секреты в открытом виде сразу уничтожаются; SecretID остаётся только
    в SecureBuf для повторных логинов. Vault недоступен → fail-closed.
    """
    if not VAULT_ADDR:
        # Dev-фолбэк без Vault (только локальная разработка)
        api_key = os.environ.get("API_KEY", "")
        admin_token = os.environ.get("ADMIN_TOKEN", "")
        _init_enc(DATA_ENC_KEY_DEV)
        if not api_key or not admin_token:
            print("WARN: Vault не настроен и API_KEY/ADMIN_TOKEN не заданы — "
                  "вебхук и /setting/ недоступны", flush=True)
        a = SecureBuf(api_key)
        b = SecureBuf(admin_token)
        ha, hb = _hash_secret(a.value), _hash_secret(b.value)
        a.destroy()
        b.destroy()
        return ha, hb

    last_err = None
    for attempt in range(1, VAULT_STARTUP_RETRIES + 1):
        try:
            # 1. SecretID: только через одноразовый wrapping-токен
            if VAULT_WRAPPING_TOKEN:
                sid = vault_unwrap_secret_id(VAULT_WRAPPING_TOKEN)
                os.environ.pop("VAULT_WRAPPING_TOKEN", None)  # сгорел — забыть
            elif VAULT_SECRET_ID_DEV:
                sid = VAULT_SECRET_ID_DEV
            else:
                raise RuntimeError("нет VAULT_WRAPPING_TOKEN — нужен wrapping-токен SecretID")

            sid_buf = SecureBuf(sid)

            # 2. Логин по AppRole (SecretID в обычные строки не перекладываем
            #    дольше, чем нужно для запроса)
            token = vault_login(sid_buf.value.decode("utf-8"))
            if not token:
                raise RuntimeError("пустой токен (проверьте роль AppRole)")

            # 3. Чтение секрета (KV v2: {"data": {"data": {...}}})
            state = {"token": token, "secret_id": sid_buf}
            resp = _authed_vault_request(state, "GET", VAULT_SECRET_PATH)
            data = (resp.get("data") or {}).get("data") or resp.get("data") or {}
            api_key = data.get("API_KEY") or data.get("api_key") or ""
            admin_token = data.get("ADMIN_TOKEN") or data.get("admin_token") or ""
            data_enc_key = data.get("DATA_ENC_KEY") or ""
            if not api_key or not admin_token:
                raise RuntimeError(f"в {VAULT_SECRET_PATH} нет API_KEY/ADMIN_TOKEN")
            if not data_enc_key:
                # Fail-closed: архив обязан шифроваться
                raise RuntimeError(f"в {VAULT_SECRET_PATH} нет DATA_ENC_KEY")
            _init_enc(data_enc_key)

            # 4. Открытый вид секретов сразу уничтожаем — дальше только образы
            a = SecureBuf(api_key)
            b = SecureBuf(admin_token)
            ha, hb = _hash_secret(a.value), _hash_secret(b.value)
            a.destroy()
            b.destroy()

            # 5. SecretID остаётся в SecureBuf для повторных логинов (403/max_ttl),
            #    нулится при завершении процесса
            atexit.register(sid_buf.destroy)
            threading.Thread(target=_renew_loop, args=(state,), daemon=True).start()
            print(f"Vault: секреты получены из {VAULT_SECRET_PATH} (AppRole, wrapped SecretID)",
                  flush=True)
            return ha, hb
        except Exception as e:
            last_err = e
            print(f"Vault: попытка {attempt}/{VAULT_STARTUP_RETRIES} не удалась: {e}", flush=True)
            time.sleep(VAULT_STARTUP_RETRY_DELAY)

    # Fail-closed: без секретов сервис не поднимается
    print(f"Vault: секреты не получены после {VAULT_STARTUP_RETRIES} попыток: {last_err}",
          flush=True)
    raise SystemExit(1)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _current_uuid(self):
        return load_config()["uuid"]

    def _answer_stats(self):
        try:
            with open(DATA_FILE, encoding="utf-8") as f:
                lines = [line for line in f if line.strip()]
        except FileNotFoundError:
            lines = []
        count = len(lines)
        last_ts = json.loads(lines[-1]).get("ts") if lines else None
        return count, last_ts

    def _admin_ok(self, body):
        token = extract_admin_token(self.path, self.headers, body)
        if ADMIN_TOKEN_HASH and safe_equal(_hash_secret(token), ADMIN_TOKEN_HASH):
            return True
        self._send_json(401, {"ok": False, "error": "invalid admin token"})
        return False

    def _resolve_form_uuid(self, url):
        m = UUID_RE.search(url)
        if m:
            return m.group(0)
        # Возможно, короткая ссылка — пробуем пройти по редиректам
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                final = resp.geturl()
            m = UUID_RE.search(final)
            if m:
                return m.group(0)
        except Exception:
            pass
        return None

    def _fetch_form_def_by_uuid(self, uuid):
        url = f"{FORMS_API}/forms/{uuid}/"
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")

    def _platform_form_def(self):
        return self._fetch_form_def_by_uuid(self._current_uuid())

    def _platform_complete(self, answers):
        req = urllib.request.Request(
            f"{FORMS_API}/forms/{self._current_uuid()}/complete",
            data=json.dumps({"answers": answers}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/health":
            self._send_json(200, {"ok": True})
            return

        # Ссылка на текущую форму — открыта (нужна для QR на главной)
        if path == "/form-link":
            self._send_json(200, {"ok": True, "form_url": load_config()["form_url"]})
            return

        # Определение формы (вопросы) — для нашей копии страницы опроса
        if path == "/form":
            try:
                status, body = self._platform_form_def()
            except Exception:
                self._send_json(502, {"ok": False, "error": "platform unavailable"})
                return
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = {"ok": False, "raw": body[:500]}
            self._send_json(status, parsed)
            return

        # Метка последнего принятого ответа — открыта без ключа:
        # по ней страница стойки понимает, что участник отправил форму.
        if path == "/last":
            try:
                with open(DATA_FILE, encoding="utf-8") as f:
                    lines = [line for line in f if line.strip()]
            except FileNotFoundError:
                lines = []
            if lines:
                last = json.loads(lines[-1])
                self._send_json(200, {"ok": True, "ts": last.get("ts"), "count": len(lines)})
            else:
                self._send_json(200, {"ok": True, "ts": None, "count": 0})
            return

        # Длинный опрос: если появился ответ новее ts — возвращаем сразу,
        # иначе держим соединение до 25 секунд. Фоновые вкладки браузеров
        # не урезают такие ожидающие запросы, поэтому страница стойки
        # узнаёт о новом ответе мгновенно.
        if path == "/wait":
            query = parse_qs(urlparse(self.path).query)
            client_ts = (query.get("ts") or [""])[0]
            deadline = time.monotonic() + 25.0
            while True:
                try:
                    with open(DATA_FILE, encoding="utf-8") as f:
                        lines = [line for line in f if line.strip()]
                except FileNotFoundError:
                    lines = []
                latest_ts = json.loads(lines[-1]).get("ts") if lines else None
                if latest_ts != client_ts or time.monotonic() >= deadline:
                    self._send_json(200, {"ok": True, "ts": latest_ts, "count": len(lines)})
                    return
                time.sleep(0.5)

        # Настройки: счётчик + текущая форма (нужен токен администратора)
        if path == "/config":
            if not self._admin_ok(""):
                return
            cfg = load_config()
            count, last_ts = self._answer_stats()
            title = None
            try:
                status, body = self._fetch_form_def_by_uuid(cfg["uuid"])
                if 200 <= status < 300:
                    title = json.loads(body).get("title")
            except Exception:
                pass
            self._send_json(200, {
                "ok": True,
                "form_url": cfg["form_url"],
                "uuid": cfg["uuid"],
                "title": title,
                "answers_count": count,
                "last_ts": last_ts,
            })
            return

        key = extract_key(self.path, self.headers, "")
        if not API_KEY_HASH or not safe_equal(_hash_secret(key), API_KEY_HASH):
            self._send_json(401, {"ok": False, "error": "invalid api key"})
            return

        if path == "/answers":
            try:
                with open(DATA_FILE, encoding="utf-8") as f:
                    answers = [json.loads(line) for line in f if line.strip()]
            except FileNotFoundError:
                answers = []
            # Зашифрованные записи расшифровываем на лету (по ключу из Vault)
            for rec in answers:
                if "enc" in rec:
                    try:
                        decrypted = json.loads(open_text(rec.pop("enc")))
                        rec["data"] = decrypted.get("data", decrypted)
                    except Exception as e:
                        rec["data"] = {"error": "decrypt failed: %s" % e}
            self._send_json(200, {"ok": True, "answers": answers})
            return

        self._send_json(405, {"ok": False, "error": "method not allowed"})

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""

        # Отправка ответов из нашей копии опроса в платформу.
        # Без ключа: это внутренний вызов страницы стойки.
        if path == "/form-submit":
            try:
                answers = json.loads(raw).get("answers")
                if not isinstance(answers, list):
                    raise ValueError("answers must be a list")
            except Exception:
                self._send_json(400, {"ok": False, "error": "answers required"})
                return
            try:
                status, body = self._platform_complete(answers)
            except Exception:
                self._send_json(502, {"ok": False, "error": "platform unavailable"})
                return
            if 200 <= status < 300:
                # Ответ принят платформой — сохраняем и у себя (в зашифрованном виде)
                payload = {"source": "replica", "answers": answers}
                sealed = seal_text(json.dumps(payload, ensure_ascii=False))
                record = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "ip": self.headers.get("X-Real-IP") or self.client_address[0],
                }
                if sealed:
                    record["enc"] = sealed
                else:
                    record["data"] = payload
                os.makedirs(DATA_DIR, exist_ok=True)
                with open(DATA_FILE, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
                print("REPLICA ACCEPTED answers=%d" % len(answers), flush=True)
            try:
                parsed = json.loads(body)
            except Exception:
                parsed = {"raw": body[:500]}
            self._send_json(status, parsed)
            return

        # Смена формы на другую (нужен токен администратора)
        if path == "/config":
            if not self._admin_ok(raw):
                return
            try:
                new_url = (json.loads(raw).get("form_url") or "").strip()
            except Exception:
                new_url = ""
            if not new_url:
                self._send_json(400, {"ok": False, "error": "form_url required"})
                return
            uuid = self._resolve_form_uuid(new_url)
            if not uuid:
                self._send_json(400, {"ok": False, "error": "не удалось распознать идентификатор формы по ссылке"})
                return
            try:
                status, body = self._fetch_form_def_by_uuid(uuid)
            except Exception:
                self._send_json(502, {"ok": False, "error": "платформа недоступна"})
                return
            if not (200 <= status < 300):
                self._send_json(400, {"ok": False, "error": "форма не найдена (HTTP %d)" % status})
                return
            try:
                form_def = json.loads(body)
                questions = form_def.get("questions") or []
                title = form_def.get("title")
            except Exception:
                questions, title = [], None
            if not questions:
                self._send_json(400, {"ok": False, "error": "в форме нет вопросов"})
                return
            save_config(new_url, uuid)
            self._send_json(200, {
                "ok": True,
                "form_url": new_url,
                "uuid": uuid,
                "title": title,
                "questions_count": len(questions),
            })
            return

        key = extract_key(self.path, self.headers, raw)
        if not API_KEY_HASH or not safe_equal(_hash_secret(key), API_KEY_HASH):
            # Без секретного материала: только путь и имена заголовков
            # (значения заголовков и тело могут содержать ключ — не логируем)
            print(
                "WEBHOOK REJECTED path=%s header_names=%s body_len=%d"
                % (self.path, ",".join(sorted(self.headers.keys())), len(raw)),
                flush=True,
            )
            self._send_json(401, {"ok": False, "error": "invalid api key"})
            return

        if path == "/answers":
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = None
            payload = parsed if parsed is not None else raw
            sealed = seal_text(json.dumps({"data": payload}, ensure_ascii=False))
            record = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "ip": self.headers.get("X-Real-IP") or self.client_address[0],
            }
            if sealed:
                record["enc"] = sealed
            else:
                record["data"] = payload
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(DATA_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            print("WEBHOOK ACCEPTED body_len=%d" % len(raw), flush=True)
            self._send_json(200, {"ok": True})
            return

        self._send_json(405, {"ok": False, "error": "method not allowed"})

    def log_message(self, fmt, *args):
        print(datetime.now().isoformat(), fmt % args, flush=True)


if __name__ == "__main__":
    API_KEY_HASH, ADMIN_TOKEN_HASH = load_secrets()

    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)

    scheme = "http"
    if TLS_CERT and TLS_KEY and os.path.exists(TLS_CERT) and os.path.exists(TLS_KEY):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(TLS_CERT, TLS_KEY)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        scheme = "https"

    print(f"Answers webhook listening on {scheme}://0.0.0.0:{PORT}", flush=True)
    server.serve_forever()
