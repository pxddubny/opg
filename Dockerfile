FROM python:3.12-slim

WORKDIR /app
COPY bot.py store.py security.py shuffle_answers.py transfer.py questions.json run.sh ./
COPY diagrams/ ./diagrams/
COPY requirements.txt ./

ENV PYTHONUNBUFFERED=1
ENV DATA_DIR=/data
RUN mkdir -p /data

# BOT_ID передаётся через переменную окружения или смонтированный .env
CMD ["python3", "bot.py"]
