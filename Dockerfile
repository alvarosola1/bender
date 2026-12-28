FROM python:3.12-slim-bookworm AS builder
ENV PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install --no-cache-dir setuptools wheel \
    && pip install --no-cache-dir --no-build-isolation --prefix=/install . \
    && mkdir -p /ms-playwright \
    && PLAYWRIGHT_BROWSERS_PATH=/ms-playwright /usr/local/bin/python -m playwright install chromium || true

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    DATA_DIR=/data PORT=8000 TZ=Europe/Madrid \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright HOME=/tmp
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg ca-certificates tzdata curl pulseaudio \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 \
    libasound2 libpango-1.0-0 libcairo2 libatspi2.0-0 libx11-6 libxcb1 \
    libxext6 libxi6 libxtst6 libxshmfence1 libxkbfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 bender
COPY --from=builder /install /usr/local
COPY --from=builder /ms-playwright /ms-playwright
WORKDIR /app
COPY --chown=bender:bender pyproject.toml README.md ./
COPY --chown=bender:bender app ./app
COPY --chown=bender:bender entrypoint.sh ./entrypoint.sh
RUN chmod +x ./entrypoint.sh \
    && mkdir -p /data && chown bender:bender /data
USER bender
EXPOSE 8000 8001
VOLUME ["/data"]
ENTRYPOINT ["./entrypoint.sh"]
CMD []
