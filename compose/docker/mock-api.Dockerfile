# syntax=docker/dockerfile:1.7
# sbam-mock-api (TD §20.2, E13.5): the mock APIs of sandbox tests. Standard library only (no pip, no
# network at build time); MOCK_CONTROL_TOKEN (or _FILE) is required, see server.py.
FROM python:3.8.0-slim
LABEL org.opencontainers.image.source="https://github.com/solutionsDigibull/BAM" \
      org.opencontainers.image.vendor="Digibull" \
      org.opencontainers.image.title="sbam-mock-api"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --gid 10001 sbam \
 && useradd --uid 10001 --gid sbam --no-create-home --shell /usr/sbin/nologin sbam
COPY --chmod=0755 compose/docker/mock-api/server.py /app/server.py
USER 10001:10001
EXPOSE 8090
HEALTHCHECK --interval=15s --timeout=3s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/health', timeout=2)"]
CMD ["python", "/app/server.py"]
