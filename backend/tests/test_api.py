"""Testes da API com o provedor falso (não gastam cota nem precisam de internet).

Rodar:  pytest -q   (dentro da pasta backend/)
"""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.providers.base import ErroProvedor, extrair_json
from app.providers.mock import ProvedorMock


def _png(largura=1600, altura=900, cor=(30, 120, 200), modo="RGB") -> bytes:
    img = Image.new(modo, (largura, altura), cor if modo == "RGB" else cor + (128,))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def ambiente(tmp_path):
    def _criar(**extras):
        settings = Settings(
            _env_file=None,
            provider="mock",
            cache_path=str(tmp_path / "cache.sqlite3"),
            rate_limit_requests=extras.pop("rate_limit_requests", 100),
            **extras,
        )
        provedor = ProvedorMock()
        return TestClient(create_app(settings, provedor)), provedor

    return _criar


def test_health(ambiente):
    cliente, _ = ambiente()
    r = cliente.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_descreve_upload_e_redimensiona(ambiente):
    cliente, _ = ambiente()
    r = cliente.post("/v1/describe", files={"imagem": ("foto.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["cache"] is False
    # 1600x900 deve chegar ao modelo como 1024x576 (lado maior limitado a 1024)
    assert "1024×576" in corpo["alt"]
    assert {"alt", "descricao_longa", "contem_texto", "texto_na_imagem", "decorativa", "uso"} <= corpo.keys()


def test_png_transparente(ambiente):
    cliente, _ = ambiente()
    r = cliente.post("/v1/describe", files={"imagem": ("logo.png", _png(200, 200, modo="RGBA"), "image/png")})
    assert r.status_code == 200, r.text


def test_cache_evita_segunda_chamada(ambiente):
    cliente, provedor = ambiente()
    arquivo = _png()
    r1 = cliente.post("/v1/describe", files={"imagem": ("a.png", arquivo, "image/png")})
    r2 = cliente.post("/v1/describe", files={"imagem": ("a.png", arquivo, "image/png")})
    assert r1.json()["cache"] is False
    assert r2.json()["cache"] is True
    assert provedor.chamadas == 1


def test_contexto_diferente_nao_usa_cache(ambiente):
    cliente, provedor = ambiente()
    arquivo = _png()
    cliente.post("/v1/describe", files={"imagem": ("a.png", arquivo, "image/png")}, data={"contexto": "Loja"})
    cliente.post("/v1/describe", files={"imagem": ("a.png", arquivo, "image/png")}, data={"contexto": "Notícia"})
    assert provedor.chamadas == 2


def test_arquivo_invalido(ambiente):
    cliente, _ = ambiente()
    r = cliente.post("/v1/describe", files={"imagem": ("x.png", b"isso nao e imagem", "image/png")})
    assert r.status_code == 422
    assert "imagem válida" in r.json()["erro"]


def test_sem_imagem(ambiente):
    cliente, _ = ambiente()
    r = cliente.post("/v1/describe", data={"contexto": "nada"})
    assert r.status_code == 422


def test_upload_grande_demais(ambiente):
    cliente, _ = ambiente(max_upload_mb=0.001)
    r = cliente.post("/v1/describe", files={"imagem": ("a.png", _png(), "image/png")})
    assert r.status_code == 422
    assert "maior que" in r.json()["erro"]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/admin",
        "http://127.0.0.1/x.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/foto.jpg",
        "file:///etc/passwd",
        "ftp://exemplo.com/a.png",
    ],
)
def test_ssrf_bloqueado(ambiente, url):
    cliente, _ = ambiente()
    r = cliente.post("/v1/describe", data={"image_url": url})
    assert r.status_code == 422, r.text


def test_limite_de_requisicoes(ambiente):
    cliente, _ = ambiente(rate_limit_requests=2)
    arquivo = {"imagem": ("a.png", _png(50, 50), "image/png")}
    assert cliente.post("/v1/describe", files=arquivo).status_code == 200
    assert cliente.post("/v1/describe", files=arquivo).status_code == 200
    r = cliente.post("/v1/describe", files=arquivo)
    assert r.status_code == 429
    assert "Retry-After" in r.headers


def test_chave_de_api_obrigatoria(ambiente):
    cliente, _ = ambiente(api_keys="segredo1,segredo2")
    arquivo = {"imagem": ("a.png", _png(50, 50), "image/png")}
    assert cliente.post("/v1/describe", files=arquivo).status_code == 401
    assert cliente.post("/v1/describe", files=arquivo, headers={"X-API-Key": "errada"}).status_code == 401
    assert cliente.post("/v1/describe", files=arquivo, headers={"X-API-Key": "segredo2"}).status_code == 200


def test_idioma_invalido(ambiente):
    cliente, _ = ambiente()
    r = cliente.post(
        "/v1/describe", files={"imagem": ("a.png", _png(50, 50), "image/png")}, data={"idioma": "pt; DROP"}
    )
    assert r.status_code == 422


def test_provedor_sem_chave_responde_503(tmp_path):
    settings = Settings(_env_file=None, provider="gemini", gemini_api_key="", cache_path=str(tmp_path / "c.db"))
    cliente = TestClient(create_app(settings))
    r = cliente.post("/v1/describe", files={"imagem": ("a.png", _png(50, 50), "image/png")})
    assert r.status_code == 503


# --- Interpretação da resposta do modelo ---------------------------------------------------

def test_extrair_json_com_cerca():
    texto = 'Aqui está:\n```json\n{"alt":"Gato","descricao_longa":"Um gato.","contem_texto":false,"texto_na_imagem":"","decorativa":false}\n```'
    assert extrair_json(texto).alt == "Gato"


def test_extrair_json_decorativa_zera_alt():
    texto = '{"alt":"Textura","descricao_longa":"Fundo.","contem_texto":false,"texto_na_imagem":"","decorativa":true}'
    assert extrair_json(texto).alt == ""


def test_extrair_json_aceita_null():
    # Resposta real do Gemini para uma foto sem texto (cabana A-frame): texto_na_imagem = null
    texto = (
        '{"alt":"Cabana em formato de A com fachada de madeira em um campo verde",'
        '"descricao_longa":"Casa triangular com telhado escuro e paredes de madeira.",'
        '"contem_texto":false,"texto_na_imagem":null,"decorativa":false}'
    )
    descricao = extrair_json(texto)
    assert descricao.texto_na_imagem == ""
    assert descricao.alt.startswith("Cabana")


def test_extrair_json_campos_ausentes_ou_nulos():
    descricao = extrair_json('{"alt":"Gato","descricao_longa":null,"contem_texto":null}')
    assert descricao.descricao_longa == ""
    assert descricao.contem_texto is False
    assert descricao.decorativa is False


def test_extrair_json_invalido():
    with pytest.raises(ErroProvedor):
        extrair_json("não consegui descrever")


def test_resposta_informa_tempo_por_etapa(ambiente):
    cliente, _ = ambiente()
    corpo = cliente.post("/v1/describe", files={"imagem": ("a.png", _png(), "image/png")}).json()
    assert set(corpo["etapas_ms"]) == {"obter_imagem", "preparar_imagem", "modelo_ia"}
    assert all(v >= 0 for v in corpo["etapas_ms"].values())


def test_jpeg_grande_reduzido_sem_perder_tamanho_final():
    from app.image_utils import normalizar_imagem

    buf = io.BytesIO()
    Image.new("RGB", (4000, 3000), (90, 120, 40)).save(buf, "JPEG", quality=90)
    saida = Image.open(io.BytesIO(normalizar_imagem(buf.getvalue(), 1024, 25_000_000)))
    assert saida.size == (1024, 768)
