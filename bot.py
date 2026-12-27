#!/usr/bin/env python3
"""Telegram-бот: тест по Книге случаев World Sailing + ППГ-25, профили, TTL и комнаты."""

import json
import logging
import os
import secrets
import signal
import time
import urllib.error
import urllib.request
from pathlib import Path

import security
import store

BASE = Path(__file__).resolve().parent
QUESTIONS = json.loads((BASE / "questions.json").read_text(encoding="utf-8"))
BY_CASE = {q["case"]: q for q in QUESTIONS}
ALL_CASES = [q["case"] for q in QUESTIONS]
LETTERS = ("A", "B", "C", "D")
RNG = secrets.SystemRandom()

LOG_FILE = BASE / "bot.log"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8")])
log = logging.getLogger("sailing_quiz")

TOKEN = None
API = None
USERS = {}
ROOMS = {}

INFO_TEXT = (
    "*Обозначения*\n\n"
    "В тексте оригинала практически во всех случаях яхты обозначаются первой буквой "
    "английского слова, описывающего их расположение:\n\n"
    "«S» — яхта правого галса (starboard),\n"
    "«P» — яхта левого галса (port),\n"
    "«W» — наветренная (windward),\n"
    "«L» — подветренная (leeward),\n"
    "«О» — наружная (outside),\n"
    "«I» — внутренняя (inside),\n"
    "«М» — яхта, находящаяся между двумя другими (middle).\n\n"
    "*Как читать схемы:*\n"
    "стрелка Wind показывает, откуда дует ветер; пунктирная окружность — зона знака "
    "(3 длины корпуса); цифры 1, 2, 3… у яхт — последовательность положений во времени."
)


# ---------- Telegram API ----------

def api(method, payload=None, timeout=30):
    url = f"{API}/{method}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            if not result.get("ok"):
                log.warning("API %s error: %s", method, result)
            return result
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:180]
            if "message is not modified" not in body:
                log.warning("API %s HTTP %s: %s", method, exc.code, body)
            return {"ok": False}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warning("API %s attempt %d failed: %s", method, attempt + 1, exc)
            time.sleep(min(2 ** attempt, 6))
    return {"ok": False}


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "Markdown", "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api("sendMessage", payload)


def edit_message(chat_id, message_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text,
               "parse_mode": "Markdown", "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api("editMessageText", payload)


def answer_callback(callback_id, text=None):
    payload = {"callback_query_id": callback_id}
    if text:
        payload["text"] = text
    return api("answerCallbackQuery", payload)


def send_photo(chat_id, path, caption=None):
    boundary = "----SailingQuizBoundary7MA4YWxkTrZu0gW"
    parts = []

    def field(name, value):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

    field("chat_id", str(chat_id))
    if caption:
        field("caption", caption)
        field("parse_mode", "Markdown")
    data = Path(path).read_bytes()
    parts.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; "
                  f"filename=\"{Path(path).name}\"\r\nContent-Type: image/jpeg\r\n\r\n").encode()
                 + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{API}/sendPhoto", data=b"".join(parts),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            if result.get("ok"):
                return result
            log.warning("sendPhoto not ok: %s", result)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:180]
            log.warning("sendPhoto HTTP %s: %s", exc.code, body)
            if exc.code in (400, 403, 404):
                return {"ok": False}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log.warning("sendPhoto attempt %d failed: %s", attempt + 1, exc)
        time.sleep(min(2 ** attempt, 4))
    return {"ok": False}


def delete_msg(chat_id, message_id, protect=None):
    if not message_id or message_id == protect:
        return
    api("deleteMessage", {"chat_id": chat_id, "message_id": message_id})


def kb(rows):
    return {"inline_keyboard": rows}


def esc(text):
    return security.esc_md(text)


def back_button():
    return {"text": "← Назад", "callback_data": "back"}


# ---------- Хранилище ----------

def get_user(chat_id, name=""):
    return store.normalize_user(store.get_user(chat_id, name, USERS), name)


def persist():
    store.save_users(USERS)
    store.save_rooms(ROOMS)


def user_display(chat_id):
    u = USERS.get(str(chat_id))
    if u and u.get("name"):
        return u["name"]
    return f"участник {chat_id}"


# ---------- Согласие ----------

def consent_gate(chat_id, name, payload=None, callback_id=None):
    """Пока согласия нет, ID не записывается на диск."""
    u = USERS.get(str(chat_id))
    if u and u.get("consent") is True:
        return False
    if callback_id:
        answer_callback(callback_id)
    first = chat_id not in store.PENDING_CONSENT
    if first:
        store.PENDING_CONSENT[chat_id] = {"name": name, "payload": payload}
    elif payload:
        store.PENDING_CONSENT[chat_id]["payload"] = payload
    if first:
        send_message(chat_id, store.consent_text(),
                     kb([[{"text": "Согласен", "callback_data": "consent:yes"},
                          {"text": "Без сохранения", "callback_data": "consent:no"}]]))
    elif callback_id:
        answer_callback(callback_id, "Сначала выберите согласие на обработку ID")
    return True


def grant_consent(chat_id, save):
    pending = store.PENDING_CONSENT.pop(chat_id, {"name": "", "payload": None})
    name = pending.get("name", "")
    if save:
        u = get_user(chat_id, name)
        u["consent"] = True
        u["consent_at"] = int(time.time())
        # Если пользователь ранее отказался от сохранения, переносим его прогресс из памяти
        ephemeral = store.EPHEMERAL.pop(str(chat_id), None)
        if ephemeral:
            for key in ("solved", "wrong", "rating", "stats", "quiz", "settings"):
                u[key] = ephemeral.get(key, u[key])
        persist()
    else:
        # При отказе переносим прежний прогресс в память и удаляем данные с диска
        prior = USERS.pop(str(chat_id), None)
        ep = store.EPHEMERAL.get(str(chat_id)) or prior or store.new_user(name)
        ep = store.normalize_user(ep, name)
        ep["consent"] = "declined"
        store.EPHEMERAL[str(chat_id)] = ep
        u = ep
        persist()
    mid = send_first_info(chat_id, u)
    send_menu(chat_id, u, note=None if save else "Режим без сохранения: прогресс не записывается.")
    payload = pending.get("payload")
    if payload and payload.startswith("r"):
        room_card(chat_id, u, payload[1:])


def send_first_info(chat_id, u):
    if u.get("info_sent") and u.get("info_message_id"):
        return u["info_message_id"]
    res = send_message(chat_id, INFO_TEXT)
    mid = res.get("result", {}).get("message_id")
    u["info_sent"] = True
    u["info_message_id"] = mid
    persist()
    return mid


def revoke_consent(chat_id, u):
    key = str(chat_id)
    if key in USERS:
        del USERS[key]
    store.EPHEMERAL[key] = u
    store.EPHEMERAL[key]["consent"] = "declined"
    persist()
    send_message(chat_id, "Согласие отозвано, сохранённые данные удалены. Прогресс текущей сессии остаётся только в памяти.",
                 kb([[back_button()]]))


# ---------- Навигация / меню ----------

def nav_replace(chat_id, u, screen, payload=None):
    u["nav"] = [{"screen": screen, "payload": payload}]
    persist()


def nav_push(chat_id, u, screen, payload=None):
    u["nav"].append({"screen": screen, "payload": payload})
    u["nav"] = u["nav"][-8:]
    persist()


def nav_current(u):
    return u["nav"][-1] if u.get("nav") else {"screen": "menu", "payload": None}


def clear_screen(chat_id, u):
    mid = u.get("dm_message_id")
    if mid:
        delete_msg(chat_id, mid, protect=u.get("info_message_id"))
        u["dm_message_id"] = None
    for mid in (u.get("photo_message_ids") or []):
        delete_msg(chat_id, mid, protect=u.get("info_message_id"))
    u["photo_message_ids"] = []
    persist()


def show_screen(chat_id, u, text, markup, force_new=False):
    """Меню обновляется на месте (editMessageText), а не новым сообщением."""
    mid = None if force_new else u.get("dm_message_id")
    if mid:
        res = edit_message(chat_id, mid, text, markup)
        if res.get("ok"):
            u["dm_message_id"] = mid
            persist()
            return mid
        delete_msg(chat_id, mid, protect=u.get("info_message_id"))
    res = send_message(chat_id, text, markup)
    mid = res.get("result", {}).get("message_id")
    u["dm_message_id"] = mid
    persist()
    return mid


def send_menu(chat_id, u, note=None):
    nav_replace(chat_id, u, "menu")
    text = "*Парусные случаи* ⛵\nКнига случаев WS 2021–2024 + сверка с ППГ-25."
    if note:
        text += f"\n\n_{esc(note)}_"
    show_screen(chat_id, u, text, kb([
        [{"text": "Тест", "callback_data": "nav:quiz_menu"},
         {"text": "Профиль", "callback_data": "nav:profile"}],
        [{"text": "Комнаты", "callback_data": "nav:rooms"},
         {"text": "Обозначения", "callback_data": "nav:info"}],
    ]))


def render_screen(chat_id, u, screen, payload=None):
    if screen == "menu":
        send_menu(chat_id, u)
    elif screen == "quiz_menu":
        st = u["settings"]
        pool_names = {"unsolved": "Нерешённые", "all": "Все", "solved": "Решённые", "wrong": "Ошибки"}
        pool_n = len(store.pool_cases(u, ALL_CASES))
        pool_row = [{"text": ("• " if st["pool"] == k else "") + label,
                     "callback_data": f"act:pool:{k}"}
                    for k, label in pool_names.items()]
        len_row = [{"text": ("• " if st["quiz_len"] == k else "") + str(k),
                    "callback_data": f"act:len:{k}"} for k in (5, 10, 15, 20)]
        show_screen(chat_id, u,
                    f"*Тест*\nПул: *{pool_names.get(st['pool'], 'Нерешённые')}* "
                    f"({pool_n} из {len(QUESTIONS)}) · вопросов: {min(st['quiz_len'], pool_n) if pool_n else 0}\n"
                    f"Решённые в пуле «Все»: {'да' if st['include_solved'] else 'нет'}",
                    kb([
                        [{"text": "Начать тест", "callback_data": "act:quiz_start"}],
                        pool_row,
                        len_row,
                        [back_button()],
                    ]))
    elif screen == "profile":
        s = u["stats"]
        acc = round(100 * s["correct"] / s["answered"]) if s["answered"] else 0
        ttl = u["settings"]["ttl_hours"]
        ttl_txt = "не повторяются" if ttl == 0 else store.TTL_LABELS.get(ttl, f"{ttl} ч")
        ep = " (без сохранения)" if store.is_ephemeral(chat_id) else ""
        text = (
            f"*Профиль*{ep}\n\n"
            f"Рейтинг: *{u['rating']}*\n"
            f"Отвечено: {s['answered']} · верно: {s['correct']} ({acc}%)\n"
            f"Ошибок на повтор: {len(u['wrong'])}\n"
            f"Пройдено случаев: {len(u['solved'])} из {len(QUESTIONS)}\n"
            f"Повтор после: {ttl_txt}"
        )
        inc = "да" if u["settings"]["include_solved"] else "нет"
        text += (f"\nРешённые в тесте: {inc}\n"
                 "Рейтинг: +10 за верный, −5 за ошибку (только 1-я попытка).\n"
                 "В обсуждении: +3 / −1 всем участникам.")
        show_screen(chat_id, u, text, kb([
            [{"text": "Настройки", "callback_data": "nav:settings"}],
            [back_button()],
        ]))
    elif screen == "settings":
        st = u["settings"]
        ttl_row = [{"text": ("• " if st["ttl_hours"] == h else "") + lab,
                    "callback_data": f"act:ttl:{h}"}
                   for h, lab in ((24, "24ч"), (72, "3д"), (168, "7д"), (720, "30д"), (0, "Нет"))]
        len_row = [{"text": ("• " if st["quiz_len"] == k else "") + str(k),
                    "callback_data": f"act:len:{k}"} for k in (5, 10, 15, 20)]
        show_screen(chat_id, u,
                    "*Настройки*\n\nTTL повтора, решённые вопросы, длина теста.",
                    kb([
                        ttl_row,
                        [{"text": f"Решённые в тесте: {'да' if st['include_solved'] else 'нет'}",
                          "callback_data": "act:toggle_solved"}],
                        len_row,
                        [{"text": "Отозвать согласие", "callback_data": "act:revoke_consent"}],
                        [back_button()],
                    ]))
    elif screen == "info":
        show_screen(chat_id, u, INFO_TEXT, kb([[back_button()]]))
    elif screen == "rooms":
        code = u.get("room")
        line = f"\nВы сейчас в комнате *{code}*." if code and code in ROOMS else ""
        show_screen(chat_id, u, f"*Комнаты*\nСовместный тест по ссылке.{line}", kb([
            [{"text": "Создать комнату", "callback_data": "nav:room_mode"},
             {"text": "Войти по коду", "callback_data": "act:join_prompt"}],
            [back_button()],
        ]))
    elif screen == "room_mode":
        show_screen(chat_id, u,
                    "*Режим комнаты*\n\n*Обсуждение* — ответ выбирает только создатель.\n"
                    "*Соревнование* — отвечают все, побеждает самый точный и быстрый.", kb([
                        [{"text": "Обсуждение", "callback_data": "act:create_discuss"},
                         {"text": "Соревнование", "callback_data": "act:create_compete"}],
                        [back_button()],
                    ]))
    elif screen == "room_size":
        mode_label = "Обсуждение" if payload == "discuss" else "Соревнование"
        show_screen(chat_id, u, f"*Новая комната · {mode_label}*\nСколько вопросов?", kb([
            [{"text": "5", "callback_data": "act:create_size:5"},
             {"text": "10", "callback_data": "act:create_size:10"},
             {"text": "15", "callback_data": "act:create_size:15"}],
            [back_button()],
        ]))
    elif screen == "room_lobby":
        render_room_lobby(chat_id, u, payload or u.get("room"))
    elif screen == "room_join_card":
        room_card(chat_id, u, payload)
    else:
        send_menu(chat_id, u)


def nav_back(chat_id, u):
    cur = nav_current(u)
    if cur["screen"] in ("quiz_question", "room_question"):
        clear_screen(chat_id, u)
    u["nav"].pop() if len(u["nav"]) > 1 else None
    cur = nav_current(u)
    render_screen(chat_id, u, cur["screen"], cur.get("payload"))


# ---------- Соло-тест ----------

def format_question(q, number=None, total=None, extra=None):
    head = f"*СЛУЧАЙ {q['case']}*"
    if number is not None and total is not None:
        head += f"  ·  {number} из {total}"
    lines = [head, f"_{esc(q.get('topic', 'Парусный случай'))}_"]
    if q.get("rules"):
        lines.append(f"*Правила:* {esc(', '.join(q['rules']))}")
    lines += ["", esc(q["situation"]), "", f"*Вопрос:* {esc(q['question'])}", ""]
    for letter, opt in zip(LETTERS, q["options"]):
        lines.append(f"*{letter}.* {esc(opt)}")
    if extra:
        lines += ["", extra]
    return "\n".join(lines)


def option_keyboard(prefix, q, extra_row=None):
    rows = [[{"text": L, "callback_data": f"{prefix}:{i}"} for i, L in enumerate(LETTERS)]]
    if extra_row:
        rows.append(extra_row)
    rows.append([back_button()])
    return kb(rows)


def send_diagrams(chat_id, u, q, caption_case=True):
    ids = []
    for i, rel in enumerate(q.get("images", [])):
        path = (BASE / rel).resolve()
        if not path.is_relative_to(BASE) or not path.exists():
            log.warning("Схема не найдена: %s (случай %s)", rel, q["case"])
            continue
        caption = f"*СЛУЧАЙ {q['case']}* · схема" if (i == 0 and caption_case) else None
        res = send_photo(chat_id, path, caption)
        if not res.get("ok"):
            log.warning("Не удалось отправить схему %s для случая %s", rel, q["case"])
            send_message(chat_id, f"_Схема к случаю {q['case']} не загрузилась — попробуйте ещё раз._")
            continue
        mid = res.get("result", {}).get("message_id")
        if mid:
            ids.append(mid)
    u["photo_message_ids"] = ids
    persist()
    return ids


def start_quiz(chat_id, u):
    clear_screen(chat_id, u)
    n = min(u["settings"]["quiz_len"], len(QUESTIONS))
    queue = store.pick_questions(u, ALL_CASES, n)
    u["quiz"] = {"queue": queue, "pos": 0, "score": 0, "locked": False, "last_message_id": None,
                 "started_at": int(time.time())}
    nav_replace(chat_id, u, "quiz_question")
    send_question(chat_id, u)


def send_question(chat_id, u):
    qz = u["quiz"]
    if qz["pos"] >= len(qz["queue"]):
        finish_quiz(chat_id, u)
        return
    clear_screen(chat_id, u)
    q = BY_CASE[qz["queue"][qz["pos"]]]
    send_diagrams(chat_id, u, q)
    text = format_question(q, qz["pos"] + 1, len(qz["queue"]))
    res = send_message(chat_id, text, option_keyboard(f"sq:{qz['pos']}", q))
    qz["last_message_id"] = res.get("result", {}).get("message_id")
    qz["locked"] = False
    persist()


def solo_answer(chat_id, u, qpos, idx):
    qz = u["quiz"]
    if qz["locked"] or qpos != qz["pos"] or idx not in range(4):
        return
    q = BY_CASE[qz["queue"][qpos]]
    correct = idx == q["correct"]
    qz["locked"] = True
    if correct:
        qz["score"] += 1
    first, delta = store.record_answer(chat_id, u, q["case"], correct,
                                       store.SOLO_CORRECT if correct else store.SOLO_WRONG)
    persist()

    header = "✅ *Верно!*" if correct else f"❌ *Неверно.* Правильный ответ — *{LETTERS[q['correct']]}*"
    parts = [header, "", f"*{LETTERS[q['correct']]}. {esc(q['options'][q['correct']])}*", ""]
    if first:
        parts.append(f"_{delta:+d} к рейтингу_")
    else:
        parts.append("_Повторная попытка: рейтинг и статистика не меняются_")
    parts.append("")
    parts.append(esc(q["explanation"]))
    if q.get("source"):
        parts += ["", f"_{esc(q['source'])}_"]
    last = qz["pos"] + 1 >= len(qz["queue"])
    markup = kb([[{"text": "Результат" if last else "Следующий случай →",
                   "callback_data": "act:next_q"}], [back_button()]])
    edit_message(chat_id, qz["last_message_id"], "\n".join(parts), markup)


def finish_quiz(chat_id, u):
    qz = u["quiz"]
    total = len(qz["queue"])
    score = qz["score"]
    percent = round(100 * score / total) if total else 0
    s = u["stats"]
    acc = round(100 * s["correct"] / s["answered"]) if s["answered"] else 0
    text = (
        f"*Тест завершён*\n\n"
        f"В этом тесте: {score} из {total} ({percent}%)\n"
        f"Общая точность: {acc}% · рейтинг: *{u['rating']}*"
    )
    clear_screen(chat_id, u)
    show_screen(chat_id, u, text, kb([
        [{"text": "Новый тест", "callback_data": "act:quiz_start"}],
        [back_button()],
    ]))
    u["quiz"] = {"queue": [], "pos": 0, "score": 0, "locked": False, "last_message_id": None}
    persist()


# ---------- Комнаты ----------

def create_room(chat_id, u, mode, size):
    if store.is_ephemeral(chat_id):
        send_message(chat_id, "Для создания комнаты нужно согласие на хранение ID (/info или /start).")
        return
    code = store.new_room_code(ROOMS)
    ROOMS[code] = {
        "code": code, "creator": chat_id, "mode": mode, "size": size,
        "status": "lobby", "participants": {str(chat_id): {"name": user_display(chat_id), "score": 0, "correct": 0, "answered": 0}},
        "queue": [], "pos": 0, "answers": {}, "question_started": 0, "delivery": {},
    }
    u["room"] = code
    persist()
    nav_push(chat_id, u, "room_lobby", code)
    render_room_lobby(chat_id, u, code)


def room_link(code):
    # Без подчёркивания: Telegram Markdown не ломает ссылку при копировании
    return f"https://t.me/parysnye_bot?start=r{code}"


def render_room_lobby(chat_id, u, code):
    room = ROOMS.get(code)
    if not room:
        send_message(chat_id, "Комната не найдена.", kb([[back_button()]]))
        return
    mode = "обсуждение" if room["mode"] == "discuss" else "соревнование"
    names = "\n".join(f"• {esc(p['name'])}" for p in room["participants"].values())
    text = (
        f"*Комната {code}* · {mode}\n"
        f"Вопросов: {room['size']} · участников: {len(room['participants'])}\n\n"
        f"_Ссылка на комнату (нажмите и скопируйте):_\n{esc(room_link(code))}\n\n"
        f"*Участники:*\n{names}"
    )
    rows = []
    if room["creator"] == chat_id and room["status"] == "lobby":
        rows.append([{"text": "Запустить", "callback_data": f"act:room_start:{code}"}])
    rows.append([{"text": "Выйти из комнаты", "callback_data": f"act:room_leave:{code}"}])
    rows.append([back_button()])
    show_screen(chat_id, u, text, kb(rows))


def room_card(chat_id, u, code):
    code = security.safe_room_code(code)
    room = ROOMS.get(code) if code else None
    if not room:
        send_message(chat_id, "Комната с таким кодом не найдена.", kb([[back_button()]]))
        return
    if int(chat_id) == room["creator"]:
        nav_replace(chat_id, u, "room_lobby", code)
        render_room_lobby(chat_id, u, code)
        return
    nav_push(chat_id, u, "room_join_card", code)
    mode = "обсуждение" if room["mode"] == "discuss" else "соревнование"
    show_screen(chat_id, u,
                f"*Комната {code}* · {mode}\nУчастников: {len(room['participants'])}\n"
                "Присоединиться?",
                kb([[{"text": "Войти", "callback_data": f"act:room_join:{code}"}], [back_button()]]))


def room_cleanup(chat_id, code):
    room = ROOMS.get(code)
    if not room:
        return
    d = room["delivery"].get(str(chat_id), {})
    u = get_user(chat_id)
    for mid in d.get("photos", []):
        delete_msg(chat_id, mid, protect=u.get("info_message_id"))
    delete_msg(chat_id, d.get("question"), protect=u.get("info_message_id"))
    room["delivery"].pop(str(chat_id), None)
    persist()


def start_room(chat_id, u, code):
    room = ROOMS.get(code)
    if not room or room["creator"] != chat_id or room["status"] != "lobby":
        return
    if store.is_ephemeral(chat_id):
        send_message(chat_id, "Запуск комнаты требует согласия на хранение ID.")
        return
    room["queue"] = store.pick_questions(u, ALL_CASES, room["size"])
    room["status"] = "active"
    room["pos"] = 0
    room["answers"] = {}
    room["delivery"] = {}
    persist()
    broadcast_room_question(code)


def broadcast_room_question(code):
    room = ROOMS.get(code)
    if not room or room["status"] != "active":
        return
    pos = room["pos"]
    if pos >= len(room["queue"]):
        finish_room(code)
        return
    q = BY_CASE[room["queue"][pos]]
    room["answers"][str(pos)] = {}
    room["question_started"] = int(time.time())
    persist()
    for cid_str in list(room["participants"]):
        cid = int(cid_str)
        u = get_user(cid)
        room_cleanup(cid, code)
        photos = send_diagrams(cid, u, q)
        note = "_Ответ выбирает создатель комнаты_" if room["mode"] == "discuss" and cid != room["creator"] else None
        text = format_question(q, pos + 1, len(room["queue"]), extra=note)
        can_answer = room["mode"] == "compete" or cid == room["creator"]
        extra_row = None
        if cid == room["creator"] and room["mode"] == "compete":
            extra_row = [{"text": "Далее →", "callback_data": f"act:room_next:{code}"}]
        markup = option_keyboard(f"ra:{code}:{pos}", q, extra_row=extra_row) if can_answer else kb([[back_button()]])
        res = send_message(cid, text, markup)
        room["delivery"][cid_str] = {"photos": photos, "question": res.get("result", {}).get("message_id")}
        persist()


def resolve_room_question(code):
    room = ROOMS.get(code)
    if not room or room["status"] != "active":
        return
    pos = room["pos"]
    q = BY_CASE[room["queue"][pos]]
    answers = room["answers"].get(str(pos), {})
    discuss = room["mode"] == "discuss"
    results = {}

    if discuss:
        # Выбор создателя применяется ко всем участникам обсуждения, но с пониженным рейтингом
        creator_ans = answers.get(str(room["creator"]))
        if creator_ans:
            correct = creator_ans["choice"] == q["correct"]
            delta = store.DISCUSS_CORRECT if correct else store.DISCUSS_WRONG
            for cid_str in list(room["participants"]):
                cid = int(cid_str)
                u = get_user(cid)
                first, _ = store.record_answer(cid, u, q["case"], correct, delta)
                p = room["participants"][cid_str]
                p["score"] += delta
                p["answered"] += 1
                if correct:
                    p["correct"] += 1
                results[cid_str] = (correct, delta, first)
    else:
        for cid_str, a in answers.items():
            cid = int(cid_str)
            if cid_str not in room["participants"]:
                continue
            u = get_user(cid)
            correct = a["choice"] == q["correct"]
            delta = store.SOLO_CORRECT if correct else store.SOLO_WRONG
            first, applied = store.record_answer(cid, u, q["case"], correct, delta)
            p = room["participants"][cid_str]
            p["score"] += delta
            p["answered"] += 1
            if correct:
                p["correct"] += 1
            results[cid_str] = (correct, applied if first else 0, first)

    for cid_str in list(room["participants"]):
        cid = int(cid_str)
        correct, delta, first = results.get(cid_str, (None, 0, True))
        d = room["delivery"].get(cid_str, {})
        mid = d.get("question")
        if not mid:
            continue
        header = ("✅ *Верно!*" if correct else
                  "❌ *Неверно*" if correct is False else
                  "⏱ *Вопрос завершён*")
        parts = [header, "", f"*Правильный ответ: {LETTERS[q['correct']]}*", ""]
        if first and delta:
            tag = "всем участникам" if discuss else "к рейтингу"
            parts.append(f"_{delta:+d} {tag}_")
        elif not first:
            parts.append("_Повторная попытка: рейтинг не меняется_")
        parts.append("")
        parts.append(esc(q["explanation"]))
        rows = []
        if cid == room["creator"]:
            rows.append([{"text": "Следующий случай →", "callback_data": f"act:room_next:{code}"}])
        rows.append([back_button()])
        edit_message(cid, mid, "\n".join(parts), kb(rows))
        d["resolved"] = True
    persist()


def room_answer(chat_id, callback_id, code, pos, idx):
    room = ROOMS.get(code)
    if not room or room["status"] != "active" or pos != room["pos"] or idx not in range(4):
        return
    cid_str = str(chat_id)
    if cid_str not in room["participants"]:
        return
    if room["mode"] == "discuss" and chat_id != room["creator"]:
        answer_callback(callback_id, "В режиме обсуждения отвечает только создатель комнаты")
        return
    answers = room["answers"].setdefault(str(pos), {})
    if cid_str in answers or room["delivery"].get(cid_str, {}).get("resolved"):
        return
    answers[cid_str] = {
        "choice": idx,
        "elapsed": max(0, int(time.time()) - room["question_started"]),
    }
    persist()
    if room["mode"] == "discuss":
        resolve_room_question(code)
    elif len(answers) >= len(room["participants"]):
        resolve_room_question(code)


def room_next(chat_id, u, code):
    room = ROOMS.get(code)
    if not room or room["creator"] != chat_id or room["status"] != "active":
        return
    pos = room["pos"]
    q = BY_CASE[room["queue"][pos]]
    # Если создатель пропустил вопрос до завершения, фиксируем разбор для всех
    if not all(room["delivery"].get(c, {}).get("resolved") for c in room["participants"]):
        resolve_room_question(code)
    for cid_str in room["participants"]:
        room_cleanup(int(cid_str), code)
    room["pos"] += 1
    persist()
    broadcast_room_question(code)


def finish_room(code):
    room = ROOMS.get(code)
    if not room:
        return
    room["status"] = "finished"
    ranked = sorted(room["participants"].items(),
                    key=lambda kv: (-kv[1]["correct"], -kv[1]["score"], -kv[1]["answered"]))
    lines = ["*Комната завершена*", "", f"Всего вопросов: {len(room['queue'])}", "", "*Итоги:*"]
    for i, (cid_str, p) in enumerate(ranked, 1):
        lines.append(f"{i}. {esc(p['name'])} — верно {p['correct']}, очки {p['score']}")
    for cid_str in list(room["participants"]):
        cid = int(cid_str)
        room_cleanup(cid, code)
        u = get_user(cid)
        u["room"] = None
        persist()
        show_screen(cid, u, "\n".join(lines), kb([[back_button()]]))
    persist()


# ---------- Обработка обновлений ----------

def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    msg_id = cb["message"]["message_id"]
    data = cb.get("data", "")
    name = (cb["from"].get("first_name") or "")[:64]
    if not security.safe_callback_data(data):
        answer_callback(cb["id"], "Некорректный запрос")
        return
    parts = data.split(":")

    consent_gate(chat_id, name, callback_id=cb["id"])
    if chat_id in store.PENDING_CONSENT:
        if parts[0] == "consent":
            answer_callback(cb["id"])
            delete_msg(chat_id, msg_id)
            grant_consent(chat_id, parts[1] == "yes")
        return

    u = get_user(chat_id, name)
    parts = data.split(":")

    if data == "back":
        answer_callback(cb["id"])
        nav_back(chat_id, u)
        return

    if parts[0] == "nav":
        answer_callback(cb["id"])
        nav_push(chat_id, u, parts[1])
        render_screen(chat_id, u, parts[1])
        return

    if parts[0] == "act":
        act = ":".join(parts[1:])
        if act == "quiz_start":
            answer_callback(cb["id"])
            start_quiz(chat_id, u)
        elif act == "toggle_solved":
            answer_callback(cb["id"])
            u["settings"]["include_solved"] = not u["settings"]["include_solved"]
            persist()
            render_screen(chat_id, u, nav_current(u)["screen"], nav_current(u).get("payload"))
        elif act.startswith(("pool:", "ttl:", "len:")):
            answer_callback(cb["id"])
            kind, val = act.split(":", 1)
            if kind == "pool" and val in ("unsolved", "all", "solved", "wrong"):
                u["settings"]["pool"] = val
            elif kind == "ttl" and security.safe_int(val, 0, 720) is not None:
                u["settings"]["ttl_hours"] = int(val)
            elif kind == "len" and security.safe_int(val, 1, 51) is not None:
                u["settings"]["quiz_len"] = int(val)
            persist()
            render_screen(chat_id, u, nav_current(u)["screen"], nav_current(u).get("payload"))
        elif act == "revoke_consent":
            answer_callback(cb["id"])
            clear_screen(chat_id, u)
            revoke_consent(chat_id, u)
        elif act == "join_prompt":
            answer_callback(cb["id"])
            show_screen(chat_id, u, "Пришлите ссылку на комнату или её 6-значный код.", kb([[back_button()]]))
            u["awaiting_room_code"] = True
            persist()
        elif act.startswith("create_"):
            answer_callback(cb["id"])
            if act in ("create_discuss", "create_compete"):
                mode = "discuss" if act == "create_discuss" else "compete"
                nav_push(chat_id, u, "room_size", mode)
                render_screen(chat_id, u, "room_size", mode)
            elif act.startswith("create_size:"):
                mode = nav_current(u).get("payload") or "compete"
                create_room(chat_id, u, mode, int(act.split(":")[1]))
        elif act.startswith("room_start:"):
            answer_callback(cb["id"])
            start_room(chat_id, u, act.split(":")[1])
        elif act.startswith("room_join:"):
            answer_callback(cb["id"])
            code = act.split(":")[1]
            room = ROOMS.get(code)
            if room and room["status"] in ("lobby", "active"):
                cid_str = str(chat_id)
                if cid_str not in room["participants"]:
                    room["participants"][cid_str] = {"name": user_display(chat_id), "score": 0, "correct": 0, "answered": 0}
                u["room"] = code
                persist()
                if room["status"] == "active":
                    broadcast_room_question(code)
                else:
                    nav_replace(chat_id, u, "room_lobby", code)
                    render_room_lobby(chat_id, u, code)
            else:
                send_message(chat_id, "Комната уже завершена или не найдена.", kb([[back_button()]]))
        elif act.startswith("room_leave:"):
            answer_callback(cb["id"])
            code = act.split(":")[1]
            room = ROOMS.get(code)
            if room:
                room_cleanup(chat_id, code)
                room["participants"].pop(str(chat_id), None)
                u["room"] = None
                persist()
            nav_replace(chat_id, u, "rooms")
            render_screen(chat_id, u, "rooms")
        elif act == "next_q":
            answer_callback(cb["id"])
            u["quiz"]["pos"] += 1
            send_question(chat_id, u)
        elif act.startswith("room_next:"):
            answer_callback(cb["id"])
            room_next(chat_id, u, act.split(":")[1])
        return

    if parts[0] == "sq":
        answer_callback(cb["id"])
        solo_answer(chat_id, u, int(parts[1]), int(parts[2]))
        return

    if parts[0] == "ra":
        room_answer(chat_id, cb["id"], parts[1], int(parts[2]), int(parts[3]))
        return


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    name = (msg.get("from", {}).get("first_name") or "")[:64]
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].lower().split("@")[0] if text else ""

    # deep link: /start rCODE (или r_CODE) либо /room CODE
    payload = None
    if cmd == "/start" and len(text.split()) > 1:
        arg = text.split()[1].upper()
        if arg.startswith("R_") and len(arg) == 8:
            payload = "r" + arg[2:]
        elif arg.startswith("R") and len(arg) == 7:
            payload = "r" + arg[1:]
    if cmd == "/room" and len(text.split()) > 1:
        payload = "r" + text.split()[1].lstrip("#").upper().removeprefix("R_")

    if consent_gate(chat_id, name, payload):
        return

    u = get_user(chat_id, name)

    if u.get("awaiting_room_code"):
        u["awaiting_room_code"] = False
        persist()
        code = security.safe_room_code(text.strip().upper().removeprefix("R_"))
        if code:
            room_card(chat_id, u, code)
        else:
            send_message(chat_id, "Нужен 6-значный код комнаты (A–Z, 2–9).", kb([[back_button()]]))
        return

    if cmd == "/info":
        nav_replace(chat_id, u, "info")
        render_screen(chat_id, u, "info")
    elif cmd in ("/start", "/help"):
        send_menu(chat_id, u)
        if payload and payload.startswith("r"):
            room_card(chat_id, u, payload[1:])
    elif cmd == "/profile":
        nav_replace(chat_id, u, "profile")
        render_screen(chat_id, u, "profile")
    elif cmd in ("/settings", "/ttl"):
        nav_replace(chat_id, u, "settings")
        render_screen(chat_id, u, "settings")
    elif cmd == "/quiz":
        start_quiz(chat_id, u)
    elif cmd == "/rooms":
        nav_replace(chat_id, u, "rooms")
        render_screen(chat_id, u, "rooms")
    elif cmd == "/room" and payload:
        room_card(chat_id, u, payload[2:])
    else:
        show_screen(chat_id, u, "Выберите раздел:", kb([
            [{"text": "Тест", "callback_data": "nav:quiz_menu"},
             {"text": "Профиль", "callback_data": "nav:profile"}],
            [{"text": "Комнаты", "callback_data": "nav:rooms"},
             {"text": "Обозначения", "callback_data": "nav:info"}],
        ]))


def check_room_timeouts():
    """Не даёт комнате зависнуть, если кто-то не ответил или создатель не нажал «Далее»."""
    now = int(time.time())
    for code, room in list(ROOMS.items()):
        if room.get("status") != "active" or not room.get("question_started"):
            continue
        elapsed = now - room["question_started"]
        pos = room["pos"]
        resolved = all(d.get("resolved") for d in room["delivery"].values())
        if not resolved and elapsed >= 90:
            resolve_room_question(code)
        elif resolved and elapsed >= 180 and room["creator"] in ROOMS[code]["participants"]:
            room_next(room["creator"], get_user(room["creator"]), code)


def main():
    global TOKEN, API, USERS, ROOMS
    TOKEN = store.load_token() if hasattr(store, "load_token") else None
    env_file = BASE / ".env"
    if not TOKEN:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("BOT_ID="):
                TOKEN = line.split("=", 1)[1].strip()
    if not TOKEN:
        raise RuntimeError("BOT_ID not found")
    API = f"https://api.telegram.org/bot{TOKEN}"

    migrated = store.migrate_legacy()
    if migrated:
        log.info("Migrated %d legacy users", migrated)
    USERS = store.load_users()
    ROOMS = store.load_rooms()
    log.info("Loaded %d questions, %d users, %d rooms", len(QUESTIONS), len(USERS), len(ROOMS))

    me = api("getMe")
    log.info("Bot: %s", me.get("result", {}).get("username"))

    offset = store.load_offset()
    if offset:
        log.info("Resuming from offset %s", offset)

    running = True

    def stop(signum, frame):
        nonlocal running
        log.info("Got signal %s, shutting down", signum)
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while running:
        try:
            check_room_timeouts()
            params = {"timeout": 20, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            resp = api("getUpdates", params, timeout=25)
            if not resp.get("ok"):
                time.sleep(2)
                continue
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                store.save_offset(offset)
                try:
                    if "callback_query" in upd:
                        handle_callback(upd["callback_query"])
                    elif "message" in upd:
                        handle_message(upd["message"])
                except Exception:
                    log.exception("Error handling update %s", upd["update_id"])
        except Exception:
            log.exception("Polling error")
            time.sleep(3)


if __name__ == "__main__":
    main()
