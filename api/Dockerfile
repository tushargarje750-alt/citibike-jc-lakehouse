FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Run as a normal user, not root. The user exists before the COPY lines so the files can be
# given to it (files copied from a Mac can be readable by their owner only).
RUN useradd --create-home --uid 10001 api

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=api:api app ./app
COPY --chown=api:api snapshot ./snapshot

USER api
EXPOSE 8000

# /health never queries Snowflake, so this check costs no warehouse time.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status != 200)"

# The app writes its own JSON request log, so uvicorn's access log is switched off.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
