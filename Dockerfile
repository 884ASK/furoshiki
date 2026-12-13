# furoshiki — app image. Dev and tests run in the same image (target "dev").
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

FROM base AS dev
COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
ENV PYTHONPATH=/app/src

FROM base AS app
COPY src /app/src
COPY packs /app/packs
ENV PYTHONPATH=/app/src FUROSHIKI_DATA=/data FUROSHIKI_PACKS=/app/packs
RUN useradd -u 1000 -m furoshiki && mkdir -p /data && chown furoshiki /data
USER furoshiki
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8765/health')"
CMD ["python", "-m", "furoshiki", "serve", "--host", "0.0.0.0", "--port", "8765"]
