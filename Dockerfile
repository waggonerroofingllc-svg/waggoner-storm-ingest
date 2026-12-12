# Always-on storm ingestion worker. Needs ~1 GB RAM (GRIB2 decode peaks ~750 MB).
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 STORM_CACHE_DIR=/app/cache
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt            # pygrib ships a wheel with eccodes bundled; no system libs needed
COPY storm_ingest ./storm_ingest
RUN useradd -m worker && mkdir -p /app/cache && chown -R worker /app
USER worker
# fails if NCEP's newest MESH file is > 30 min old (also prints DB freshness when DATABASE_URL is set)
HEALTHCHECK --interval=5m --timeout=60s CMD python -m storm_ingest --healthcheck || exit 1
# live run every 10 min, every 3 min while hail >= 0.75" fell in the last hour; SIGTERM-safe
CMD ["python", "-m", "storm_ingest", "--loop", "--interval", "600", "--active-interval", "180"]
