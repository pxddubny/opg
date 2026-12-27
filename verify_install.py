#!/usr/bin/env python3
"""Read-only проверка установки бота на целевой машине.

Не печатает токен и персональные данные; обращение к Telegram API делается
локально с токеном из .env и выводится только имя бота.

Запуск: python3 verify_install.py
"""

import json
import os
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", BASE)).resolve()
ok = True


def check(cond, label, detail=""):
    global ok
    mark = "OK  " if cond else "FAIL"
    if not cond:
        ok = False
    print(f"[{mark}] {label}" + (f" — {detail}" if detail else ""))


def get_token():
    for line in (BASE / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("BOT_ID="):
            return line.split("=", 1)[1].strip()
    return ""


def main():
    check(sys.version_info >= (3, 10), "Python >= 3.10", f"{sys.version_info.major}.{sys.version_info.minor}")
    for f in ("bot.py", "store.py", "security.py", "questions.json", "run.sh", ".env", ".env.example"):
        check((BASE / f).is_file(), f"файл {f}")
    check((BASE / "diagrams").is_dir(), "папка diagrams")

    questions = json.loads((BASE / "questions.json").read_text(encoding="utf-8"))
    check(len(questions) >= 50, "банк вопросов", f"{len(questions)}")
    missing_img = [q["case"] for q in questions for rel in q.get("images", []) if not (BASE / rel).exists()]
    check(not missing_img, "схемы на месте", f"отсутствуют: {missing_img}" if missing_img else "все")
    cnt = Counter("ABCD"[q["correct"]] for q in questions)
    check(all(5 <= cnt[L] <= 22 for L in "ABCD"), "распределение ответов", dict(cnt))

    for f in ("users.json", "stats.json", "rooms.json", "offset.txt"):
        check((DATA / f).exists(), f"данные DATA_DIR/{f}" if DATA != BASE else f"данные {f}")

    token = get_token()
    check(bool(token) and "YOUR_TELEGRAM" not in token, ".env: BOT_ID заполнен (не выводится)")
    if token:
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=10) as r:
                me = json.loads(r.read().decode())
            check(me.get("ok"), "токен валиден", f"@{me['result']['username']}")
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getWebhookInfo", timeout=10) as r:
                wh = json.loads(r.read().decode())
            check(not wh["result"]["url"], "long polling (вебхук не мешает)")
        except urllib.error.HTTPError as exc:
            check(False, "токен Telegram",
                  f"HTTP {exc.code} — {'токен отозван или неверный, обновите BOT_ID в .env' if exc.code == 401 else exc.reason}")
        except Exception as exc:
            check(False, "связь с Telegram API", type(exc).__name__)

    try:
        out = subprocess.check_output(["pgrep", "-af", "python3 bot.py"], text=True).strip().splitlines()
        check(len(out) == 1, "один экземпляр бота", f"{len(out)}")
    except (subprocess.CalledProcessError, FileNotFoundError):
        check(False, "процесс бота не запущен")

    if (BASE / ".git").exists():
        tracked = subprocess.check_output(["git", "ls-files"], text=True, cwd=BASE).splitlines()
        check(".env" not in tracked, "git: .env не отслеживается")
        check(bool(token) and all(token not in (BASE / f).read_text(errors="ignore")
                                 for f in tracked if (BASE / f).is_file()),
              "git: токена нет в отслеживаемых файлах")

    print("\nИТОГ:", "всё в порядке ✅" if ok else "есть проблемы ❌")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
