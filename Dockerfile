# IntakeFlow - one container per client (tenant). Mount the tenant directory at /tenant.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install ".[all]" && useradd --create-home --uid 10001 intakeflow

USER intakeflow
VOLUME ["/tenant"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health').status==200 else 1)"

# Review UI + API + background inbox polling.
CMD ["intakeflow", "serve", "-c", "/tenant/config.yaml", "--host", "0.0.0.0", "--port", "8080", "--poll"]
