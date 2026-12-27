#!/usr/bin/env bash
# Запуск бота с автоперезапуском и защитой от двух одновременно работающих экземпляров.
set -u
cd "$(dirname "$0")"

exec 9>bot.lock
if ! flock -n 9; then
    echo "$(date '+%F %T') another run.sh already holds bot.lock" >> bot.log
    exit 1
fi

child=""
stop() {
    if [ -n "$child" ] && kill -0 "$child" 2>/dev/null; then
        kill -TERM "$child" 2>/dev/null || true
        for _ in 1 2 3 4 5 6 7 8; do
            kill -0 "$child" 2>/dev/null || break
            sleep 0.5
        done
        kill -KILL "$child" 2>/dev/null || true
    fi
    exit 0
}
trap stop TERM INT

while true; do
    echo "$(date '+%F %T') starting bot.py" >> bot.log
    python3 bot.py >> bot.log 2>&1 &
    child=$!
    wait "$child"
    code=$?
    child=""
    echo "$(date '+%F %T') bot.py exited with code $code, restarting in 3s" >> bot.log
    sleep 3
done
