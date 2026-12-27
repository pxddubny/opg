#!/usr/bin/env bash
# Установка бота на новой машине.
set -euo pipefail
cd "$(dirname "$0")"

if ! python3 -c 'import sys; assert sys.version_info >= (3, 10)' 2>/dev/null; then
    echo "Нужен Python 3.10 или новее" >&2
    exit 1
fi

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Создан .env из .env.example — впишите ваш BOT_ID от @BotFather и запустите снова."
    exit 0
fi

python3 - <<'EOF'
import json, os, sys, urllib.request
sys.path.insert(0, '.')
import store
token = None
for line in open('.env', encoding='utf-8'):
    if line.strip().startswith('BOT_ID='):
        token = line.split('=', 1)[1].strip()
if not token or 'YOUR_TELEGRAM' in token:
    sys.exit('BOT_ID не задан в .env')
with urllib.request.urlopen(f'https://api.telegram.org/bot{token}/getMe', timeout=15) as r:
    d = json.loads(r.read().decode())
print('Токен проверен:', d['result']['username'])
EOF

echo "Запуск бота..."
nohup setsid ./run.sh >/dev/null 2>&1 < /dev/null &
sleep 2
echo "Готово. Лог: bot.log"
