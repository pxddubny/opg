#!/usr/bin/env python3
"""Валидация входных данных и безопасное экранирование для Telegram Markdown."""

import re

ROOM_CODE_RE = re.compile(r"^[A-Z2-9]{6}$")
INT_RE = re.compile(r"^\d{1,4}$")
POOL_VALUES = ("unsolved", "all", "solved", "wrong")
CALLBACK_PREFIXES = ("consent", "back", "nav", "act", "sq", "ra")


def esc_md(text):
    """Экранирует спецсимволы Telegram Markdown, включая '_' в URL и именах."""
    return (str(text).replace("\\", "\\\\").replace("*", "\\*")
            .replace("_", "\\_").replace("`", "\\`").replace("[", "\\[")
            .replace("]", "\\]"))


def safe_int(value, min_val=0, max_val=1000000):
    if isinstance(value, bool) or not INT_RE.fullmatch(str(value)):
        return None
    n = int(value)
    return n if min_val <= n <= max_val else None


def safe_room_code(value):
    v = str(value).strip().upper()
    return v if ROOM_CODE_RE.fullmatch(v) else None


def safe_callback_data(data):
    """Пропускает только ожидаемые форматы callback_data, остальное отбрасывает."""
    if not isinstance(data, str) or len(data) > 80:
        return False
    p = data.split(":")
    if p[0] not in CALLBACK_PREFIXES:
        return False
    if p[0] == "consent":
        return len(p) == 2 and p[1] in ("yes", "no")
    if p[0] == "back":
        return len(p) == 1
    if p[0] == "nav":
        return len(p) == 2 and p[1] in ("quiz_menu", "profile", "settings", "rooms",
                                        "room_mode", "room_size", "room_lobby", "info")
    if p[0] == "sq":
        return len(p) == 3 and safe_int(p[1], 0, 100) is not None and safe_int(p[2], 0, 3) is not None
    if p[0] == "ra":
        return (len(p) == 4 and safe_room_code(p[1]) is not None
                and safe_int(p[2], 0, 100) is not None and safe_int(p[3], 0, 3) is not None)
    if p[0] == "act":
        a = p[1:]
        if a[0] in ("quiz_start", "join_prompt", "revoke_consent"):
            return len(a) == 1
        if a[0] == "toggle_solved":
            return len(a) == 1
        if a[0] == "pool" or a[0] == "ttl" or a[0] == "len":
            return len(a) == 2
        if a[0] in ("cycle_pool", "cycle_ttl", "cycle_len"):
            return len(a) == 1
        if a[0] == "next_q":
            return len(a) == 1
        if a[0] in ("create_discuss", "create_compete"):
            return len(a) == 1
        if a[0] == "create_size":
            return len(a) == 2 and safe_int(a[1], 1, 51) is not None
        if a[0] in ("room_start", "room_join", "room_leave", "room_next"):
            return len(a) == 2 and safe_room_code(a[1]) is not None
    return False
