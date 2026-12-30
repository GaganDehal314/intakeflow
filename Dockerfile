# IntakeFlow: one container per company. Mount the company's directory at /tenant.
# EXTRAS: which optional parts go in (pyproject.toml). Empty gives the small image for a machine with 1 GB,
# without marks on scans, the learning word reader, Postgres, SFTP and Microsoft 365.
FROM python:3.12-slim AS build
ARG EXTRAS=all
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY eval ./eval
RUN pip wheel --no-cache-dir --wheel-dir /wheels ".${EXTRAS:+[$EXTRAS]}"

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl && rm -rf /wheels \
 && useradd --create-home --uid 10001 intakeflow && mkdir /tenant && chown intakeflow /tenant
USER intakeflow
WORKDIR /home/intakeflow
VOLUME ["/tenant"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --retries=3 --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4)"]

# Review screen, API, upload queue and inbox polling.
CMD ["intakeflow", "serve", "-c", "/tenant/config.yaml", "--host", "0.0.0.0", "--port", "8080", "--poll"]
