#!/bin/sh
# Перешифровка архива ответов data/answers.jsonl при смене DATA_ENC_KEY.
#
# Использование (ключи передаются ТОЛЬКО через окружение, не в argv):
#   OLD_PASS=<старый DATA_ENC_KEY> NEW_PASS=<новый DATA_ENC_KEY> ./rotate-data-key.sh
#
# Старые (незашифрованные) записи остаются как есть; записи с полем "enc"
# расшифровываются старым ключом и зашифровываются новым (AES-256-CBC + HMAC).

set -e

if [ -z "$OLD_PASS" ] || [ -z "$NEW_PASS" ]; then
    echo "Задайте OLD_PASS и NEW_PASS в окружении." >&2
    exit 1
fi

export OLD_PASS NEW_PASS

python3 - <<'EOF'
import hashlib, hmac, json, os, subprocess, sys

ENC = ["openssl", "enc", "-aes-256-cbc", "-a", "-A", "-salt",
       "-pbkdf2", "-iter", "100000", "-pass", "env:SK_ROTATE_PASS"]
DEC = ["openssl", "enc", "-d", "-aes-256-cbc", "-a", "-A",
       "-pbkdf2", "-iter", "100000", "-pass", "env:SK_ROTATE_PASS"]

def run(args, data, password):
    env = dict(os.environ)
    env["SK_ROTATE_PASS"] = password
    p = subprocess.run(args, input=data, capture_output=True, env=env, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:200])
    return p.stdout

def hkey(password):
    return hmac.new(password.encode("ascii"), b"survey-archive-hmac-v1", hashlib.sha256).digest()

def seal(plaintext, password):
    ct = run(ENC, plaintext.encode("utf-8"), password).decode("ascii").strip()
    mac = hmac.new(hkey(password), ct.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{ct}:{mac}"

def open_seal(sealed, password):
    ct, mac = sealed.rsplit(":", 1)
    want = hmac.new(hkey(password), ct.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, want):
        raise ValueError("HMAC mismatch — неверный старый ключ")
    return run(DEC, ct.encode("ascii"), password).decode("utf-8")

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "answers.jsonl")
with open(path, encoding="utf-8") as f:
    lines = [line for line in f if line.strip()]

changed = 0
out = []
for line in lines:
    rec = json.loads(line)
    if "enc" in rec:
        plain = open_seal(rec["enc"], os.environ["OLD_PASS"])
        rec["enc"] = seal(plain, os.environ["NEW_PASS"])
        changed += 1
    out.append(json.dumps(rec, ensure_ascii=False))

with open(path, "w", encoding="utf-8") as f:
    f.write("\n".join(out) + ("\n" if out else ""))

print(f"Перешифровано записей: {changed}")
EOF
