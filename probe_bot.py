#!/usr/bin/env python3
"""Безопасный smoke-тест бота на работающей машине.

НЕ трогает users.json / rooms.json / stats.json / offset.txt и НЕ отправляет
сообщений реальным пользователям: все вызовы Telegram API подменены заглушкой,
данные пишутся во временную папку. Проверяет только логику на текущем коде
+ read-only getMe/getWebhookInfo по токену из локального .env.

Запуск: python3 probe_bot.py
"""

import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import bot
import security
import store

tmp = Path(tempfile.mkdtemp(prefix="sailing-probe-"))
store.USERS_FILE = tmp / "users.json"
store.ROOMS_FILE = tmp / "rooms.json"
store.STATS_FILE = tmp / "stats.json"
store.OFFSET_FILE = tmp / "offset.txt"
store.EPHEMERAL.clear()
store.PENDING_CONSENT.clear()

sent = []
mid = [100]


def fake_api(method, payload=None, timeout=30):
    sent.append((method, payload))
    if method == "sendMessage":
        mid[0] += 1
        return {"ok": True, "result": {"message_id": mid[0]}}
    return {"ok": True, "result": True}


def fake_photo(chat_id, path, caption=None):
    sent.append(("sendPhoto", {"chat_id": chat_id, "path": path}))
    mid[0] += 1
    return {"ok": True, "result": {"message_id": mid[0]}}


bot.api = fake_api
bot.send_photo = fake_photo
bot.USERS = {}
bot.ROOMS = {}
bot.TOKEN = "PROBE"
bot.API = "https://api.telegram.org/botPROBE"


def msg(chat, text, name="Probe"):
    sent.clear()
    bot.handle_message({"chat": {"id": chat}, "from": {"first_name": name}, "text": text})
    return list(sent)


def cb(chat, data, name="Probe"):
    sent.clear()
    bot.handle_callback({"id": "probe", "from": {"first_name": name},
                         "message": {"chat": {"id": chat}, "message_id": 100, "text": ""},
                         "data": data})
    return list(sent)


def check(cond, label):
    print(("[OK  ] " if cond else "[FAIL] ") + label)
    if not cond:
        raise AssertionError(label)


def main():
    print("=== Smoke-тест логики бота (без воздействия на живые данные) ===")
    r = msg(9001, "/start", "Alice")
    check("Согласие" in r[0][1]["text"], "первый запуск: запрос согласия")
    check(not store.USERS_FILE.exists(), "до согласия ID не пишется на диск")
    r = cb(9001, "consent:yes")
    check("9001" in json.loads(store.USERS_FILE.read_text()), "согласие: профиль создан")
    check(any("Обозначения" in p.get("text", "") for _, p in r if isinstance(p, dict)),
          "постоянное сообщение с обозначениями")

    # меню редактируется на месте, везде есть «← Назад»
    for screen in ("nav:profile", "nav:settings", "nav:rooms", "nav:room_mode", "nav:info", "nav:quiz_menu"):
        cb(9001, screen)
        r = cb(9001, "back")
        check(any(m == "editMessageText" for m, _ in r), f"«Назад» из {screen} редактирует меню")

    # настройки отдельными кнопками
    cb(9001, "nav:quiz_menu")
    r = cb(9001, "act:pool:all")
    markup = [p for m, p in r if m == "editMessageText"][-1]["reply_markup"]
    labels = [b["text"] for row in markup["inline_keyboard"] for b in row]
    check("• Все" in labels and "5" in labels and "• 10" in labels, "кнопки пула и длины")
    cb(9001, "act:len:5")
    check(bot.get_user(9001)["settings"]["quiz_len"] == 5, "длина теста меняется")

    # соло-тест: ответ, рейтинг, первая попытка
    r = cb(9001, "act:quiz_start")
    qmsg = [p for m, p in r if m == "sendMessage"][-1]
    ans = [b["callback_data"] for row in qmsg["reply_markup"]["inline_keyboard"]
           for b in row if b["callback_data"].startswith("sq:")]
    check(len(ans) == 4, "кнопки A–D корректны")
    q = bot.BY_CASE[bot.get_user(9001)["quiz"]["queue"][0]]
    r = cb(9001, ans[q["correct"]])
    check(any(m == "editMessageText" for m, _ in r), "ответ A–D обрабатывается")
    check(bot.get_user(9001)["rating"] == 10, "рейтинг +10 за верный")

    # повторная попытка не меняет рейтинг
    cb(9001, "back")
    cb(9001, "act:pool:solved")
    cb(9001, "act:quiz_start")
    cb(9001, f"sq:0:{q['correct']}")
    check(bot.get_user(9001)["rating"] == 10 and bot.get_user(9001)["stats"]["answered"] == 1,
          "только первая попытка учитывается")

    # комнаты: создание, ссылка, обсуждение
    msg(9002, "/start", "Bob")
    cb(9002, "consent:yes")
    cb(9002, "nav:rooms")
    cb(9002, "act:create_discuss")
    r = cb(9002, "act:create_size:5")
    code = bot.get_user(9002)["room"]
    lobby = [p for m, p in r if m in ("sendMessage", "editMessageText")][-1]
    check("\\_" in lobby["text"] and "start=r" in lobby["text"], "ссылка комнаты экранирована")
    msg(9003, "/start", "Carol")
    cb(9003, "consent:yes")
    msg(9003, f"/start r{code}")
    cb(9003, f"act:room_join:{code}")
    check(len(bot.ROOMS[code]["participants"]) == 2, "участник вошёл по ссылке")
    cb(9002, f"act:room_start:{code}")
    q = bot.BY_CASE[bot.ROOMS[code]["queue"][0]]
    r = cb(9003, f"ra:{code}:0:{q['correct']}")
    check(any("создатель" in str(p.get("text", "")) for _, p in r), "обсуждение: отвечает только создатель")
    cb(9002, f"ra:{code}:0:{q['correct']}")
    check(bot.get_user(9002)["rating"] == 3 and bot.get_user(9003)["rating"] == 3,
          "обсуждение: +3 всем участникам")

    # безопасность
    check(not security.safe_callback_data("act:room_start:../../etc/passwd"), "валидация callback_data")
    check(security.safe_room_code("ABC234") == "ABC234", "валидация кода комнаты")

    # read-only проверка токена из локального .env, если он есть
    env = BASE / ".env"
    if env.exists():
        token = ""
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("BOT_ID="):
                token = line.split("=", 1)[1].strip()
        if token and "YOUR_TELEGRAM" not in token:
            try:
                with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=10) as resp:
                    me = json.loads(resp.read().decode())
                print(f"[OK  ] токен жив: @{me['result']['username']} (живой бот не затронут)")
            except urllib.error.HTTPError as exc:
                print(f"[WARN] локальный токен: HTTP {exc.code} (на той машине может быть другой токен)")
            except Exception as exc:
                print(f"[WARN] проверка токена: {type(exc).__name__}")
    print("=== Smoke-тест пройден ✅ ===")


if __name__ == "__main__":
    main()
