# Imagem para Render, Hugging Face Spaces (SDK Docker) ou qualquer servidor com Docker.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /srv

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# O .dockerignore impede que .env, cache e testes entrem na imagem
COPY backend/app backend/app
COPY frontend frontend

# Usuário sem privilégios
RUN useradd --create-home --uid 10001 app && chown -R app /srv
USER app

WORKDIR /srv/backend
EXPOSE 8000
# --no-proxy-headers: o uvicorn NÃO reescreve o IP do cliente a partir do X-Forwarded-For
# (forjável no Render). O IP real vem de CLIENT_IP_HEADERS (cabeçalho do Cloudflare).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-proxy-headers --no-server-header --timeout-keep-alive 5"]
