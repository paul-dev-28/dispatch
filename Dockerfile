FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/agent \
    EVAL_RESULTS_DIR=/tmp/eval/results

WORKDIR /app

COPY agent/requirements.txt ./agent/requirements.txt
RUN pip install --no-cache-dir -r agent/requirements.txt

COPY agent ./agent

EXPOSE 8000

CMD ["sh", "-c", "uvicorn server:app --app-dir /app/agent --host 0.0.0.0 --port ${PORT:-8000}"]