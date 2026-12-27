#!/usr/bin/env python3
"""Перемешивает варианты ответа с помощью криптографически стойкого ГПСЧ (secrets.SystemRandom)
и пересчитывает ссылки на варианты в разборах. Проверяет равномерность распределения.

Использование:
    python3 shuffle_answers.py            # перемешать questions.json и проверить
    python3 shuffle_answers.py --check    # только проверить распределение
"""

import json
import re
import secrets
import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent
QUESTIONS_FILE = BASE / "questions.json"
LETTERS = "ABCD"
RNG = secrets.SystemRandom()  # системный криптографически стойкий генератор (/dev/urandom)


def remap_refs(text, old_to_new, wrong_old):
    """Заменяет ссылки «Вариант N» (0-based) и «Первый/Второй/Третий неверный вариант»
    на новые буквы A–D после перестановки вариантов."""
    ord_map = {"первый": 0, "второй": 1, "третий": 2, "1-й": 0, "2-й": 1, "3-й": 2}

    def ord_repl(m):
        idx = wrong_old[ord_map[m.group(1).lower()]]
        cap = m.group(0)[0].isupper()
        return ("Вариант" if cap else "вариант") + " " + LETTERS[old_to_new[idx]]

    text = re.sub(r"\b(Первый|Второй|Третий|1-й|2-й|3-й)\s+неверный вариант\b",
                  ord_repl, text, flags=re.I)

    def repl(m):
        prefix = m.group(1) or ""
        word = m.group(2)
        tokens = re.findall(r"[0-3]|[A-D]", m.group(3))
        letters = []
        for t in tokens:
            idx = int(t) if t.isdigit() else LETTERS.index(t)
            letters.append(LETTERS[old_to_new[idx]])
        cap = word[0].isupper() and prefix == ""
        base = ("Варианты" if cap else "варианты") if len(letters) > 1 else ("Вариант" if cap else "вариант")
        joiner = " и " if len(letters) == 2 else ", "
        return prefix + base + " " + joiner.join(letters)

    text = re.sub(r"(^|[.]\s+|\n)?\b(Вариант|вариант|Варианты|варианты)\s+"
                  r"((?:[0-3]|[A-D])(?:\s+и\s+(?:[0-3]|[A-D]))?)", repl, text)
    text = re.sub(r"(?<=\. )вариант ([A-D])", r"Вариант \1", text)
    return text


def shuffle_all(questions):
    for q in questions:
        c_old = q["correct"]
        perm = list(range(4))
        RNG.shuffle(perm)
        old_to_new = {old: new for new, old in enumerate(perm)}
        q["options"] = [q["options"][old] for old in perm]
        q["correct"] = old_to_new[c_old]
        q["explanation"] = remap_refs(q["explanation"], old_to_new, [i for i in range(4) if i != c_old])
    return questions


def report(questions):
    counts = Counter(LETTERS[q["correct"]] for q in questions)
    n = len(questions)
    expected = n / 4
    chi2 = sum((counts.get(L, 0) - expected) ** 2 / expected for L in LETTERS)
    print(f"Вопросов: {n}")
    for L in LETTERS:
        c = counts.get(L, 0)
        print(f"  {L}: {c:3d} ({100 * c / n:5.1f}%)")
    print(f"χ² = {chi2:.2f} (при 3 ст. св. порог 95% = 7.81)")
    # Проверка, что ссылки в разборах не указывают на верный вариант
    bad = []
    for q in questions:
        corr = LETTERS[q["correct"]]
        for m in re.finditer(r"(?i)\bварианты?\s+([A-D])(?:\s+и\s+([A-D]))?", q["explanation"]):
            if corr in [g.upper() for g in m.groups() if g]:
                bad.append((q["case"], m.group(0)))
    print("Ошибочные ссылки на верный вариант в разборах:", bad or "нет")
    return counts, chi2, bad


def main():
    questions = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    if "--check" not in sys.argv:
        shuffle_all(questions)
        QUESTIONS_FILE.write_text(json.dumps(questions, ensure_ascii=False, indent=1), encoding="utf-8")
        print("Перемешано с помощью secrets.SystemRandom и сохранено.")
    counts, chi2, bad = report(questions)
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
