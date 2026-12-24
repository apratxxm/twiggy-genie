# For a container host such as Google Cloud Run. Vercel doesn't use this file: see docs/DEPLOY.md.

# 1. Build the web app.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# 2. The server, with only what it needs to run.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY twiggy/ twiggy/
COPY --from=web /web/dist web/dist
USER 10001
# Cloud Run says which port to listen on.
CMD ["sh", "-c", "exec uvicorn twiggy.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
