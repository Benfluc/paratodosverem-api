"""ParaTodosVerem API: recebe uma imagem e devolve texto alternativo e descrição para acessibilidade.

Rodar localmente:  uvicorn app.main:app --reload   (dentro da pasta backend/)
Documentação interativa: http://localhost:8000/docs
"""

import hmac
import re
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .cache import CacheDescricoes
from .config import Settings, get_settings
from .image_utils import ErroImagem, baixar_imagem, hash_bytes, normalizar_imagem
from .prompt import PROMPT_VERSION, SYSTEM_PROMPT, montar_pedido
from .providers import ErroProvedor, Provedor, criar_provedor
from .ratelimit import LimitadorRequisicoes
from .schemas import RespostaDescricao, Uso

MAX_CONTEXTO = 1500
_IDIOMA_VALIDO = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class ErroApi(Exception):
    def __init__(self, status: int, mensagem: str, headers: dict[str, str] | None = None):
        self.status, self.mensagem, self.headers = status, mensagem, headers


def create_app(settings: Settings | None = None, provedor: Provedor | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="ParaTodosVerem API",
        version="1.0.0",
        description="Gera texto alternativo (alt) e descrição #ParaTodosVerem para imagens.",
    )
    app.state.settings = settings
    app.state.provedor = provedor  # criado sob demanda, para a API subir mesmo sem chave
    app.state.cache = CacheDescricoes(settings.cache_path)
    app.state.limitador = LimitadorRequisicoes(settings.rate_limit_requests, settings.rate_limit_window_seconds)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["X-API-Key", "Content-Type"],
    )

    @app.exception_handler(ErroApi)
    async def _tratar_erro(_: Request, exc: ErroApi):
        return JSONResponse(status_code=exc.status, content={"erro": exc.mensagem}, headers=exc.headers)

    def _provedor() -> Provedor:
        if app.state.provedor is None:
            try:
                app.state.provedor = criar_provedor(settings)
            except ErroProvedor as exc:
                raise ErroApi(503, f"Provedor de IA indisponível: {exc}") from exc
        return app.state.provedor

    def _identificar_cliente(request: Request) -> str:
        chaves = settings.api_keys_set
        chave = request.headers.get("x-api-key", "")
        if chaves:
            if not any(hmac.compare_digest(chave, valida) for valida in chaves):
                raise ErroApi(401, "Chave de API ausente ou inválida (cabeçalho X-API-Key).")
            return f"chave:{chave}"
        # Modo demonstração: limita por IP. Atrás de proxy (Render, HF), o IP real vem no
        # X-Forwarded-For; desligue TRUST_PROXY se a API estiver exposta diretamente.
        ip = request.client.host if request.client else "desconhecido"
        if settings.trust_proxy and request.headers.get("x-forwarded-for"):
            ip = request.headers["x-forwarded-for"].split(",")[0].strip()
        return f"ip:{ip}"

    @app.get("/", include_in_schema=False)
    def raiz():
        return RedirectResponse("/demo/" if _FRONTEND.exists() else "/docs")

    @app.get("/health", tags=["status"])
    def health():
        return {
            "status": "ok",
            "provedor": settings.provider,
            "imagens_em_cache": app.state.cache.total(),
            "versao_prompt": PROMPT_VERSION,
        }

    @app.post("/v1/describe", response_model=RespostaDescricao, tags=["descrição"])
    def descrever(
        request: Request,
        imagem: UploadFile | None = File(default=None, description="Arquivo de imagem (JPEG, PNG, WebP, GIF)"),
        image_url: str | None = Form(default=None, description="Ou: URL pública da imagem"),
        contexto: str | None = Form(default=None, description="Texto da página em volta da imagem"),
        idioma: str = Form(default="pt-BR", description="Idioma da descrição (ex.: pt-BR, en, es)"),
    ):
        inicio = time.perf_counter()
        cliente = _identificar_cliente(request)
        permitido, espera = app.state.limitador.permitir(cliente)
        if not permitido:
            raise ErroApi(429, f"Limite de requisições atingido. Tente em {espera}s.", {"Retry-After": str(espera)})

        if not _IDIOMA_VALIDO.match(idioma):
            raise ErroApi(422, "Idioma inválido. Use um código como pt-BR, en ou es.")
        contexto = (contexto or "").strip()[:MAX_CONTEXTO] or None

        # 1) Obter os bytes da imagem
        try:
            if imagem is not None and imagem.filename:
                dados = imagem.file.read(settings.max_upload_bytes + 1)
                if len(dados) > settings.max_upload_bytes:
                    raise ErroImagem(f"Imagem maior que {settings.max_upload_mb:g} MB.")
            elif image_url:
                dados = baixar_imagem(image_url.strip(), settings.max_upload_bytes)
            else:
                raise ErroImagem("Envie um arquivo no campo 'imagem' ou uma URL no campo 'image_url'.")
            if not dados:
                raise ErroImagem("Arquivo vazio.")
        except ErroImagem as exc:
            raise ErroApi(422, str(exc)) from exc
        except Exception as exc:  # timeout, conexão recusada etc.
            raise ErroApi(422, f"Não foi possível obter a imagem: {exc.__class__.__name__}") from exc

        # 2) Cache
        provedor = _provedor()
        chave = CacheDescricoes.montar_chave(
            hash_bytes(dados), idioma, contexto, provedor.nome, provedor.modelo, PROMPT_VERSION
        )
        em_cache = app.state.cache.obter(chave)
        if em_cache is not None:
            return RespostaDescricao(
                **em_cache.model_dump(),
                provedor=provedor.nome,
                modelo=provedor.modelo,
                cache=True,
                tempo_ms=int((time.perf_counter() - inicio) * 1000),
                uso=Uso(tokens_entrada=0, tokens_saida=0),
            )

        # 3) Normalizar e chamar o modelo
        try:
            jpeg = normalizar_imagem(dados, settings.max_image_side_px, settings.max_image_pixels)
        except ErroImagem as exc:
            raise ErroApi(422, str(exc)) from exc
        try:
            resultado = provedor.descrever(jpeg, montar_pedido(idioma, contexto), SYSTEM_PROMPT)
        except ErroProvedor as exc:
            if exc.temporario:
                raise ErroApi(503, str(exc), {"Retry-After": "15"}) from exc
            raise ErroApi(502, str(exc)) from exc

        app.state.cache.salvar(chave, resultado.descricao)
        return RespostaDescricao(
            **resultado.descricao.model_dump(),
            provedor=provedor.nome,
            modelo=resultado.modelo or provedor.modelo,
            cache=False,
            tempo_ms=int((time.perf_counter() - inicio) * 1000),
            uso=resultado.uso,
        )

    # Serve a página de demonstração e o snippet em /demo (um único deploy para tudo)
    if _FRONTEND.exists():
        app.mount("/demo", StaticFiles(directory=_FRONTEND, html=True), name="demo")

    return app


app = create_app()
