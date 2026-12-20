FROM python:3.12-slim

WORKDIR /app

# DejaVu fonts are needed for the lootdrop card renderer (Pillow truetype).
# tzdata ships the timezone database so a TZ env var (set in docker-compose)
# actually resolves — without it the container falls back to UTC.
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core tzdata \
    && rm -rf /var/lib/apt/lists/*

# Copy and install dependencies first for better layer caching
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

# Copy application code after dependencies are installed
COPY . .

# What !version reports. .git is not in the image, so the commit has to be
# handed in at build time: CI passes it, and a local build does with
#   COMMIT_SHA=$(git rev-parse HEAD) docker compose up -d --build
# Declared last so a new commit only rebuilds these cheap layers.
ARG COMMIT_SHA=unknown
ENV COMMIT_SHA=${COMMIT_SHA}
RUN date -u +%s > .build_time

CMD ["python3", "./bot.py"]
