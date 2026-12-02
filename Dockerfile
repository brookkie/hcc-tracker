FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/app/data

WORKDIR /app

COPY requirements.txt .
# Installs Playwright + headless Chromium + the Linux libraries it needs.
RUN pip install -r requirements.txt \
 && playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/*

COPY tracker ./tracker

# Run as a normal user, not root.
RUN useradd --create-home bot && mkdir -p /app/data && chown -R bot /app/data
USER bot

# "Healthy" = the loop finished a check in the last 45 minutes.
HEALTHCHECK --interval=5m --timeout=10s --start-period=5m --retries=2 \
  CMD python -c "import time,sys; sys.exit(0 if time.time()-float(open('/app/data/alive').read())<2700 else 1)"

CMD ["python", "-m", "tracker"]
