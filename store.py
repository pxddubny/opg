#!/usr/bin/env python3
"""Хранилище бота: данные пользователей по Telegram ID, комнаты, согласие на обработку ID,
TTL повторения случаев, рейтинг и агрегированная статистика."""

import json
import os
import secrets
import shutil
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE)).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
USERS_FILE = DATA_DIR / "users.json"
ROOMS_FILE = DATA_DIR / "rooms.json"
STATS_FILE = DATA_DIR / "stats.json"
LEGACY_STATE = DATA_DIR / "state.json"
LEGACY_BACKUP = DATA_DIR / "state.legacy.json"
OFFSET_FILE = DATA_DIR / "offset.txt"

DEFAULT_TTL_HOURS = 24 * 7
TTL_OPTIONS = [24, 24 * 3, 24 * 7, 24 * 30, 0]  # 0 = не повторять никогда
TTL_LABELS = {24: "24 часа", 24 * 3: "3 дня", 24 * 7: "7 дней", 24 * 30: "30 дней", 0: "никогда"}
LENGTH_OPTIONS = [5, 10, 15, 20, 51]
RNG = secrets.SystemRandom()

# Пользователи, отказавшиеся от сохранения: данные живут только в памяти процесса.
EPHEMERAL = {}
# Ожидающие согласия: ID не записывается на диск до ответа пользователя.
PENDING_CONSENT = {}


def _read(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return default


def _write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_users():
    return _read(USERS_FILE, {})


def save_users(users):
    # В ephemeral-режиме на диск не пишем ничего, кроме уже сохранённых пользователей
    _write(USERS_FILE, users)


def load_rooms():
    return _read(ROOMS_FILE, {})


def save_rooms(rooms):
    _write(ROOMS_FILE, rooms)


def load_stats():
    return _read(STATS_FILE, {"case_wrong": {}})


def save_stats(stats):
    _write(STATS_FILE, stats)


def load_offset():
    try:
        return int(OFFSET_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def save_offset(value):
    OFFSET_FILE.write_text(str(value), encoding="utf-8")


def new_user(name=""):
    return {
        "name": name,
        "consent": False,
        "consent_at": None,
        "settings": {"ttl_hours": DEFAULT_TTL_HOURS, "quiz_len": 10,
                     "include_solved": False, "pool": "unsolved"},
        "solved": {},          # case -> timestamp
        "wrong": [],           # список номеров случаев, решённых неверно
        "rating": 0,
        "stats": {"answered": 0, "correct": 0},
        "info_sent": False,
        "info_message_id": None,
        "quiz": {"queue": [], "pos": 0, "score": 0, "locked": False, "last_message_id": None},
        "photo_message_ids": [],
        "nav": ["menu"],
        "room": None,
        "dm_message_id": None,
    }


def normalize_user(u, name=""):
    base = new_user(name)
    for k, v in base.items():
        u.setdefault(k, v)
    u.setdefault("settings", {})
    for k, v in base["settings"].items():
        u["settings"].setdefault(k, v)
    if u["settings"].get("pool") not in ("unsolved", "all", "solved", "wrong"):
        u["settings"]["pool"] = "unsolved"
    u.setdefault("stats", {})
    for k, v in base["stats"].items():
        u["stats"].setdefault(k, v)
    u.setdefault("quiz", {})
    for k, v in base["quiz"].items():
        u["quiz"].setdefault(k, v)
    if "ttl_hours" in u:
        u["settings"]["ttl_hours"] = u.pop("ttl_hours")
    return u


def migrate_legacy():
    """Переносит прогресс из старого state.json без потери данных."""
    if not LEGACY_STATE.exists():
        return
    users = load_users()
    legacy = _read(LEGACY_STATE, {})
    now = int(time.time())
    migrated = 0
    for cid, old in legacy.items():
        if cid not in users:
            u = new_user()
            u["solved"] = {str(c): now for c in old.get("seen", [])}
            u["wrong"] = list(old.get("wrong", []))
            u["rating"] = int(old.get("score", 0)) * 10
            u["stats"] = {"answered": len(old.get("seen", [])), "correct": int(old.get("score", 0))}
            u["info_sent"] = bool(old.get("info_sent"))
            u["info_message_id"] = old.get("info_message_id")
            u["photo_message_ids"] = list(old.get("photo_message_ids", []))
            u["quiz"] = {
                "queue": list(old.get("quiz", [])),
                "pos": int(old.get("pos", 0)),
                "score": int(old.get("score", 0)),
                "locked": bool(old.get("locked", False)),
                "last_message_id": old.get("last_message_id"),
            }
            # Согласие запрашиваем повторно, но весь прежний прогресс сохраняем
            u["consent"] = None
            users[cid] = u
            migrated += 1
    if migrated:
        save_users(users)
        if not LEGACY_BACKUP.exists():
            shutil.copy2(LEGACY_STATE, LEGACY_BACKUP)
        LEGACY_STATE.rename(LEGACY_STATE.with_suffix(".migrated"))
    return migrated


def is_ephemeral(chat_id):
    return chat_id in EPHEMERAL


def get_user(chat_id, name="", users=None):
    own = users is None
    if own:
        users = load_users()
    key = str(chat_id)
    if is_ephemeral(chat_id):
        if key not in EPHEMERAL:
            EPHEMERAL[key] = new_user(name)
            EPHEMERAL[key]["consent"] = "declined"
        return normalize_user(EPHEMERAL[key], name)
    u = users.get(key)
    if u is None:
        u = new_user(name)
        users[key] = u
        if own:
            save_users(users)
    return normalize_user(u, name)


def save_user(chat_id, user):
    if is_ephemeral(chat_id):
        EPHEMERAL[str(chat_id)] = user
        return
    users = load_users()
    users[str(chat_id)] = user
    save_users(users)


def consent_text():
    return (
        "*Согласие на обработку данных*\n\n"
        "Для сохранения прогресса, настроек, рейтинга и участия в комнатах бот хранит "
        "ваш Telegram ID, статистику ответов и настройки. Данные используются только "
        "внутри бота и не передаются третьим лицам.\n\n"
        "Согласны на хранение ID?\n"
        "При отказе бот работает без сохранения: прогресс и настройки не записываются."
    )


def available_cases(user, all_cases, now=None):
    """Случаи, которые можно задать с учётом TTL пользователя."""
    now = now or int(time.time())
    ttl_h = user["settings"]["ttl_hours"]
    solved = user["solved"]
    if ttl_h == 0:
        return [c for c in all_cases if str(c) not in solved]
    limit = ttl_h * 3600
    return [c for c in all_cases
            if str(c) not in solved or now - int(solved[str(c)]) >= limit]


def pool_cases(user, all_cases, now=None):
    """Возвращает список случаев согласно пулу пользователя, TTL и настройке «решённые»."""
    now = now or int(time.time())
    st = user["settings"]
    ttl_h = st["ttl_hours"]
    solved = user["solved"]
    wrong = set(int(c) for c in user["wrong"])
    limit = ttl_h * 3600

    def ttl_ok(c):
        ts = solved.get(str(c))
        return ts is None or (ttl_h > 0 and now - int(ts) >= limit)

    mode = st.get("pool", "unsolved")
    if mode == "unsolved":
        pool = [c for c in all_cases if ttl_ok(c)]
    elif mode == "solved":
        pool = [c for c in all_cases if str(c) in solved]
    elif mode == "wrong":
        pool = [c for c in all_cases if c in wrong]
    else:  # "all"
        if st.get("include_solved"):
            pool = list(all_cases)
        else:
            pool = [c for c in all_cases if ttl_ok(c)]
    return pool


def pick_questions(user, all_cases, n):
    """Выбирает n случайных случаев из пула пользователя."""
    pool = pool_cases(user, all_cases)
    RNG.shuffle(pool)
    if len(pool) < n and user["settings"].get("pool", "unsolved") == "unsolved":
        # Если все случаи уже решены и TTL не истёк — добираем самые давние
        solved = user["solved"]
        oldest = sorted([c for c in all_cases if str(c) in solved],
                        key=lambda c: int(solved[str(c)]))
        pool += [c for c in oldest if c not in pool]
    return pool[:n]


SOLO_CORRECT = 10
SOLO_WRONG = -5
DISCUSS_CORRECT = 3
DISCUSS_WRONG = -1


def record_answer(chat_id, user, case_num, correct, rating_delta=0, now=None):
    """Учитывает только ПЕРВУЮ попытку пользователя по случаю.
    Возвращает (первая_ли_это_попытка, начисленный_рейтинг)."""
    now = now or int(time.time())
    key = str(case_num)
    first = key not in user["solved"]
    applied = 0
    if first:
        user["solved"][key] = now
        user["stats"]["answered"] += 1
        if correct:
            user["stats"]["correct"] += 1
            if case_num in user["wrong"]:
                user["wrong"].remove(case_num)
        else:
            if case_num not in user["wrong"]:
                user["wrong"].append(case_num)
            stats = load_stats()
            stats["case_wrong"][key] = stats["case_wrong"].get(key, 0) + 1
            save_stats(stats)
        applied = int(rating_delta)
        user["rating"] += applied
        save_user(chat_id, user)
    return first, applied


def new_room_code(rooms):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        code = "".join(RNG.choice(alphabet) for _ in range(6))
        if code not in rooms:
            return code
