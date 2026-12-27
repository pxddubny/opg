#!/usr/bin/env python3
"""Бесшовный перенос бота на другую машину.

Экспорт (на старой машине, после остановки бота):
    python3 transfer.py export                       -> sailing-backup-YYYYMMDD-HHMM.tar.gz
    python3 transfer.py export --encrypt             -> sailing-backup-...tar.gz.enc
    python3 transfer.py export --out /path/to/backup.tar.gz

Импорт (на новой машине):
    python3 transfer.py import sailing-backup-....tar.gz
    python3 transfer.py import sailing-backup-....tar.gz.enc --decrypt

Шифрование: AES-256-GCM, ключ из пароля через scrypt (нужен cryptography:
pip install -r requirements-encryption.txt). Пароль можно передать через
переменную окружения TRANSFER_KEY, иначе запросится с клавиатуры.
"""

import argparse
import base64
import datetime
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import store

DATA_FILES = ("users.json", "rooms.json", "stats.json", "offset.txt")
ASSET_FILES = ("questions.json",)


def build_archive():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in ASSET_FILES:
            p = store.BASE / rel
            if p.exists():
                tar.add(p, arcname=rel)
        diagrams = store.BASE / "diagrams"
        if diagrams.exists():
            tar.add(diagrams, arcname="diagrams")
        for name in DATA_FILES:
            p = store.DATA_DIR / name
            if p.exists():
                tar.add(p, arcname=name)
    return buf.getvalue()


def encrypt(blob, key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    import secrets
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    derived = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(key.encode("utf-8"))
    ct = AESGCM(derived).encrypt(nonce, blob, None)
    payload = {"alg": "AES-256-GCM", "kdf": "scrypt", "salt": base64.b64encode(salt).decode(),
               "nonce": base64.b64encode(nonce).decode(),
               "data": base64.b64encode(ct).decode()}
    return json.dumps(payload).encode("utf-8")


def decrypt(blob, key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    payload = json.loads(blob.decode("utf-8"))
    salt = base64.b64decode(payload["salt"])
    nonce = base64.b64decode(payload["nonce"])
    ct = base64.b64decode(payload["data"])
    derived = Scrypt(salt=salt, length=32, n=2**14, r=8, p=1).derive(key.encode("utf-8"))
    return AESGCM(derived).decrypt(nonce, ct, None)


def get_key():
    key = os.environ.get("TRANSFER_KEY")
    if not key:
        import getpass
        key = getpass.getpass("Пароль для шифрования: ")
    if not key or len(key) < 8:
        sys.exit("Пароль слишком короткий (минимум 8 символов)")
    return key


def do_export(args):
    blob = build_archive()
    out = Path(args.out) if args.out else store.BASE / (
        "sailing-backup-" + datetime.datetime.now().strftime("%Y%m%d-%H%M") + ".tar.gz")
    if args.encrypt or args.out and str(out).endswith(".enc"):
        try:
            blob = encrypt(blob, get_key())
        except ImportError:
            sys.exit("Для --encrypt установите: pip install -r requirements-encryption.txt")
        out = out.with_suffix(out.suffix + ".enc") if not str(out).endswith(".enc") else out
    out.write_bytes(blob)
    print(f"Архив создан: {out} ({out.stat().st_size} байт)")


def safe_extract(blob):
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for m in tar.getmembers():
            target = (store.DATA_DIR if m.name in DATA_FILES else store.BASE) / m.name
            if not target.resolve().is_relative_to(store.DATA_DIR if m.name in DATA_FILES else store.BASE):
                sys.exit(f"Небезопасный путь в архиве: {m.name}")
        for m in tar.getmembers():
            if not (m.isfile() or m.isdir()):
                sys.exit(f"Недопустимый тип элемента в архиве: {m.name}")
            dest_dir = store.DATA_DIR if m.name in DATA_FILES else store.BASE
            target = (dest_dir / m.name)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(m) as src, open(target, "wb") as dst:
                    dst.write(src.read())
    print("Данные восстановлены. Скопируйте .env с токеном и запустите ./run.sh")


def do_import(args):
    blob = Path(args.file).read_bytes()
    if args.decrypt or str(args.file).endswith(".enc"):
        try:
            blob = decrypt(blob, get_key())
        except ImportError:
            sys.exit("Для расшифровки установите: pip install -r requirements-encryption.txt")
    safe_extract(blob)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--out")
    e.add_argument("--encrypt", action="store_true")
    i = sub.add_parser("import")
    i.add_argument("file")
    i.add_argument("--decrypt", action="store_true")
    args = ap.parse_args()
    (do_export if args.cmd == "export" else do_import)(args)


if __name__ == "__main__":
    main()
