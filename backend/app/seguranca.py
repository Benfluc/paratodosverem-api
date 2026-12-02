"""Middlewares de segurança em ASGI puro (rodam antes do FastAPI ler o corpo)."""

import json

from starlette.exceptions import HTTPException

_CSP_DEMO = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' https: data: blob:; "
    "connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class _CorpoGrandeDemais(HTTPException):
    """HTTPException para que o FastAPI a repasse como 413 (e não como erro genérico 400)."""

    def __init__(self, max_bytes: int):
        super().__init__(413, f"Envio maior que {max_bytes // (1024 * 1024)} MB.")


class LimiteCorpo:
    """Recusa com 413 corpos maiores que `max_bytes`, sem recebê-los inteiros.

    Sem isso, o servidor recebe e grava em disco o upload completo (ex.: 2 GB) antes de a
    aplicação conseguir conferir o tamanho. Confere o Content-Length declarado e também
    conta os bytes de fato recebidos (para envios "chunked" ou Content-Length mentiroso).
    """

    def __init__(self, app, max_bytes: int, caminhos: tuple[str, ...] = ("/",)):
        self.app = app
        self.max_bytes = max_bytes
        self.caminhos = caminhos

    async def _responder_413(self, send):
        corpo = json.dumps({"erro": f"Envio maior que {self.max_bytes // (1024 * 1024)} MB."}).encode()
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(corpo)).encode()),
                        (b"connection", b"close")],
        })
        await send({"type": "http.response.body", "body": corpo})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(self.caminhos):
            return await self.app(scope, receive, send)

        for nome, valor in scope["headers"]:
            if nome == b"content-length":
                try:
                    declarado = int(valor)
                except ValueError:
                    declarado = self.max_bytes + 1
                if declarado > self.max_bytes:
                    return await self._responder_413(send)

        recebidos = 0
        resposta_iniciada = False

        async def receive_limitado():
            nonlocal recebidos
            mensagem = await receive()
            if mensagem["type"] == "http.request":
                recebidos += len(mensagem.get("body", b""))
                if recebidos > self.max_bytes:
                    raise _CorpoGrandeDemais(self.max_bytes)
            return mensagem

        async def send_rastreado(mensagem):
            nonlocal resposta_iniciada
            if mensagem["type"] == "http.response.start":
                resposta_iniciada = True
            await send(mensagem)

        try:
            await self.app(scope, receive_limitado, send_rastreado)
        except _CorpoGrandeDemais:
            if not resposta_iniciada:
                await self._responder_413(send)


class CabecalhosSeguranca:
    """Acrescenta cabeçalhos de segurança a todas as respostas.

    A política de conteúdo (CSP) estrita vale só para as páginas de /demo; a página /docs
    (Swagger) carrega arquivos de uma CDN e quebraria com ela.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        demo = scope["path"].startswith("/demo")

        async def send_com_cabecalhos(mensagem):
            if mensagem["type"] == "http.response.start":
                cabecalhos = list(mensagem.get("headers", []))
                existentes = {nome.lower() for nome, _ in cabecalhos}
                extras = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"strict-transport-security", b"max-age=31536000"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                ]
                if demo:
                    extras.append((b"content-security-policy", _CSP_DEMO.encode()))
                cabecalhos += [(n, v) for n, v in extras if n not in existentes]
                mensagem = {**mensagem, "headers": cabecalhos}
            await send(mensagem)

        await self.app(scope, receive, send_com_cabecalhos)
