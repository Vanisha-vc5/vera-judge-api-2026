FROM python:3.12-slim
WORKDIR /srv/vera
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    VERA_PRELOAD=false VERA_DB=/data/judge.sqlite3 PORT=8080
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd -r -u 10001 vera && mkdir /data && chown vera /data
COPY app/ ./app/
USER vera
VOLUME ["/data"]
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\""]
