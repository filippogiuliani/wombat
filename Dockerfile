# 1) Build the frontend (Svelte + Vite)
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npx vite build --outDir /web/dist

# 2) Flask backend serving the API and the frontend
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=Europe/Rome
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt
COPY backend/*.py ./
# famkit: the shared code (git submodule: clone with --recurse-submodules or run "git submodule update --init")
COPY backend/famkit/*.py ./famkit/
COPY --from=web /web/dist ./static
EXPOSE 3004
CMD ["python", "app.py"]
