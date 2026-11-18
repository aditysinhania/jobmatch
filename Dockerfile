FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json* ./frontend/
RUN npm --prefix frontend install
COPY frontend ./frontend
RUN npm --prefix frontend run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=3000
WORKDIR /app
RUN useradd --create-home --uid 10001 appuser
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY worker ./worker
COPY evals ./evals
COPY docs ./docs
COPY public ./public
COPY .env.example ./
COPY docker-entrypoint.sh ./docker-entrypoint.sh
COPY --from=frontend-build /app/frontend/dist ./frontend/dist
RUN chmod +x /app/docker-entrypoint.sh && chown -R appuser:appuser /app
USER appuser
EXPOSE 3000
CMD ["/app/docker-entrypoint.sh"]
