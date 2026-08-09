FROM python:3.11-slim

WORKDIR /app

# Сертификаты нужны для HTTPS к GigaChat / Яндексу
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

CMD ["python", "-m", "app.bot"]
