"""ParaTodosVerem API: recebe uma imagem e devolve texto alternativo e descrição para acessibilidade.

Rodar localmente:  uvicorn app.main:app --reload   (dentro da pasta backend/)
Documentação interativa: http://localhost:8000/docs
"""

import hmac
import ipaddress
import logging
import re
import time
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .cache import CacheDescricoes
from .config import Settings, get_settings
from .image_utils import ErroImagem, baixar_imagem, hash_bytes, normalizar_imagem
from .prompt import PROMPT_VERSION, SYSTEM_PROMPT, montar_pedido
from .providers import ErroProvedor, Provedor, criar_provedor
from .ratelimit import CotaDiaria, LimitadorRequisicoes
from .schemas import Etapas, RespostaDescricao, Uso
from .seguranca import CabecalhosSeguranca, LimiteCorpo

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("paratodosverem")

MAX_CONTEXTO = 1500
MAX_URL = 2048
_IDIOMA_VALIDO = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
_FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class ErroApi(Exception):
    def __init__(self, status: int, mensagem: str, headers: dict[str, str] | None = None):
        self.status, self.mensagem, self.headers = status, mensagem, headers


def create_app(settings: Settings | None = None, provedor: Provedor | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="ParaTodosVerem API",
        version="1.1.0",
        description="Gera texto alternativo (alt) e descrição #ParaTodosVerem para imagens.",
    )
    app.state.settings = settings
    app.state.provedor = provedor  # criado sob demanda, para a API subir mesmo sem chave
    app.state.cache = CacheDescricoes(settings.cache_path, settings.cache_max_entries)
    app.state.limitador = LimitadorRequisicoes(settings.rate_limit_requests, settings.rate_limit_window_seconds)
    app.state.cota = CotaDiaria(settings.daily_limit)

    # Ordem: o último adicionado é o mais externo. O limite de corpo roda antes de tudo,
    # para recusar uploads gigantes sem recebê-los inteiros.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["X-API-Key", "Content-Type"],
        max_age=600,
    )
    app.add_middleware(CabecalhosSeguranca)
    # Margem de 64 KB para os campos de texto e a estrutura do multipart
    app.add_middleware(LimiteCorpo, max_bytes=settings.max_upload_bytes + 64 * 1024, caminhos=("/v1/",))

    @app.exception_handler(ErroApi)
    async def _tratar_erro(_: Request, exc: ErroApi):
        return JSONResponse(status_code=exc.status, content={"erro": exc.mensagem}, headers=exc.headers)

    @app.exception_handler(StarletteHTTPException)
    async def _tratar_http(_: Request, exc: StarletteHTTPException):
        mensagem = exc.detail if isinstance(exc.detail, str) else "Requisição inválida."
        return JSONResponse(status_code=exc.status_code, content={"erro": mensagem}, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _tratar_validacao(_: Request, exc: RequestValidationError):
        # Só campo e mensagem: não ecoamos o valor enviado (pode ser binário ou conter dados do usuário)
        detalhes = [{"campo": ".".join(map(str, e.get("loc", []))), "mensagem": e.get("msg", "")} for e in exc.errors()[:5]]
        return JSONResponse(status_code=422, content={"erro": "Dados do pedido inválidos.", "detalhes": detalhes})

    @app.exception_handler(Exception)
    async def _erro_inesperado(_: Request, exc: Exception):
        log.exception("Erro inesperado")
        return JSONResponse(status_code=500, content={"erro": "Erro interno. Tente de novo mais tarde."})

    def _provedor() -> Provedor:
        if app.state.provedor is None:
            try:
                app.state.provedor = criar_provedor(settings)
            except ErroProvedor as exc:
                log.error("Não foi possível criar o provedor %r: %s", settings.provider, exc)
                raise ErroApi(503, "O serviço de IA não está configurado no momento.") from exc
        return app.state.provedor

    def _ip_cliente(request: Request) -> tuple[str, str]:
        """Devolve (ip, origem). Só confia nos cabeçalhos listados em CLIENT_IP_HEADERS."""
        for cabecalho in settings.client_ip_headers_list:
            valor = request.headers.get(cabecalho, "").strip()
            if valor:
                try:
                    return str(ipaddress.ip_address(valor)), cabecalho
                except ValueError:
                    continue  # valor malformado: ignora em vez de usar como identificador
        return (request.client.host if request.client else "desconhecido"), "conexao"

    def _identificar_cliente(request: Request) -> str:
        chaves = settings.api_keys_set
        if chaves:
            chave = request.headers.get("x-api-key", "")
            for valida in chaves:
                if hmac.compare_digest(chave.encode(), valida.encode()):
                    return f"chave:{valida}"
            raise ErroApi(401, "Chave de API ausente ou inválida (cabeçalho X-API-Key).")
        return f"ip:{_ip_cliente(request)[0]}"

    @app.get("/", include_in_schema=False)
    def raiz():
        return RedirectResponse("/demo/" if _FRONTEND.exists() else "/docs")

    @app.get("/health", tags=["status"])
    def health(request: Request):
        # Sem números internos: só o necessário para monitorar e conferir a configuração.
        # "ip_cliente_via" diz de onde veio o IP (nome do cabeçalho), nunca o IP em si.
        return {"status": "ok", "versao_prompt": PROMPT_VERSION, "ip_cliente_via": _ip_cliente(request)[1]}

    @app.post("/v1/describe", response_model=RespostaDescricao, tags=["descrição"])
    def descrever(
        request: Request,
        imagem: UploadFile | None = File(default=None, description="Arquivo de imagem (JPEG, PNG, WebP, GIF)"),
        image_url: str | None = Form(default=None, description="Ou: URL pública de uma imagem ou de uma página"),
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

        def _ms(desde: float) -> int:
            return int((time.perf_counter() - desde) * 1000)

        # 1) Obter os bytes da imagem
        t_obter = time.perf_counter()
        try:
            if imagem is not None and imagem.filename:
                dados = imagem.file.read(settings.max_upload_bytes + 1)
                if len(dados) > settings.max_upload_bytes:
                    raise ErroImagem(f"Imagem maior que {settings.max_upload_mb:g} MB.")
            elif image_url:
                url = image_url.strip()
                if len(url) > MAX_URL:
                    raise ErroImagem("URL longa demais.")
                dados = baixar_imagem(url, settings.max_upload_bytes)
            else:
                raise ErroImagem("Envie um arquivo no campo 'imagem' ou uma URL no campo 'image_url'.")
            if not dados:
                raise ErroImagem("Arquivo vazio.")
        except ErroImagem as exc:
            raise ErroApi(422, str(exc)) from exc
        except Exception as exc:  # timeout, conexão recusada etc.
            log.info("Falha ao obter imagem por URL: %r", exc)
            raise ErroApi(422, "Não foi possível baixar a imagem desse endereço. Tente enviar o arquivo.") from exc

        etapas = Etapas(obter_imagem=_ms(t_obter))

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
                tempo_ms=_ms(inicio),
                etapas_ms=etapas,
                uso=Uso(tokens_entrada=0, tokens_saida=0),
            )

        # 3) Normalizar e chamar o modelo (respeitando o teto diário global)
        t_preparar = time.perf_counter()
        try:
            jpeg = normalizar_imagem(dados, settings.max_image_side_px, settings.max_image_pixels)
        except ErroImagem as exc:
            raise ErroApi(422, str(exc)) from exc
        etapas.preparar_imagem = _ms(t_preparar)
        if not app.state.cota.consumir():
            raise ErroApi(
                503,
                "A demonstração atingiu o limite de descrições de hoje. Volte amanhã!",
                {"Retry-After": "3600"},
            )
        t_modelo = time.perf_counter()
        try:
            resultado = provedor.descrever(jpeg, montar_pedido(idioma, contexto), SYSTEM_PROMPT)
        except ErroProvedor as exc:
            if exc.temporario:
                app.state.cota.devolver()
                raise ErroApi(503, str(exc), {"Retry-After": "15"}) from exc
            raise ErroApi(502, str(exc)) from exc

        etapas.modelo_ia = _ms(t_modelo)
        app.state.cache.salvar(chave, resultado.descricao)
        modelo_usado = resultado.modelo or provedor.modelo
        log.info(
            "descricao modelo=%s total=%dms obter=%dms preparar=%dms ia=%dms",
            modelo_usado, _ms(inicio), etapas.obter_imagem, etapas.preparar_imagem, etapas.modelo_ia,
        )
        return RespostaDescricao(
            **resultado.descricao.model_dump(),
            provedor=provedor.nome,
            modelo=modelo_usado,
            cache=False,
            tempo_ms=_ms(inicio),
            etapas_ms=etapas,
            uso=resultado.uso,
        )

    # Serve a página de demonstração e o snippet em /demo (um único deploy para tudo)
    if _FRONTEND.exists():
        app.mount("/demo", StaticFiles(directory=_FRONTEND, html=True), name="demo")

    return app


app = create_app()
