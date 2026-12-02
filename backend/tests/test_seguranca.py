"""Testes de segurança: cada teste reproduz uma falha encontrada na auditoria de 02/12/2026."""

import io
import socket
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import image_utils
from app.config import Settings
from app.image_utils import ErroImagem, _conferir_ip_conectado, _extrair_og_image, _validar_url_publica
from app.main import create_app
from app.providers.mock import ProvedorMock
from app.ratelimit import LimitadorRequisicoes
from app.schemas import Descricao
from tests.test_api import _png


@pytest.fixture
def criar(tmp_path):
    def _criar(**extras):
        provedor = extras.pop("provedor", None) or ProvedorMock()
        settings = Settings(_env_file=None, provider="mock", cache_path=str(tmp_path / "c.db"), **extras)
        return TestClient(create_app(settings, provedor)), provedor

    return _criar


def _arquivo(tamanho=40, cor=(10, 20, 30)):
    return {"imagem": ("a.png", _png(tamanho, tamanho, cor), "image/png")}


# --- 1. IP do visitante não pode ser forjado --------------------------------------------------

def test_x_forwarded_for_forjado_nao_contorna_limite(criar):
    cliente, _ = criar(rate_limit_requests=3)
    codigos = [
        cliente.post("/v1/describe", files=_arquivo(), headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code
        for i in range(10)
    ]
    assert codigos.count(200) == 3
    assert codigos.count(429) == 7


def test_x_forwarded_for_ignorado_mesmo_se_configurado(criar):
    cliente, _ = criar(rate_limit_requests=2, client_ip_headers="x-forwarded-for")
    codigos = [
        cliente.post("/v1/describe", files=_arquivo(), headers={"X-Forwarded-For": f"203.0.113.{i}"}).status_code
        for i in range(5)
    ]
    assert codigos.count(429) == 3


def test_cabecalho_do_cloudflare_separa_visitantes(criar):
    cliente, _ = criar(rate_limit_requests=1, client_ip_headers="cf-connecting-ip,true-client-ip")
    a = {"CF-Connecting-IP": "198.51.100.1"}
    b = {"CF-Connecting-IP": "198.51.100.2"}
    assert cliente.post("/v1/describe", files=_arquivo(), headers=a).status_code == 200
    assert cliente.post("/v1/describe", files=_arquivo(), headers=a).status_code == 429
    assert cliente.post("/v1/describe", files=_arquivo(), headers=b).status_code == 200


def test_cabecalho_malformado_nao_vira_identificador(criar):
    cliente, _ = criar(rate_limit_requests=1, client_ip_headers="cf-connecting-ip")
    # Valores inválidos caem no IP da conexão, que é o mesmo para todos: o 2º pedido é barrado
    assert cliente.post("/v1/describe", files=_arquivo(), headers={"CF-Connecting-IP": "lixo1"}).status_code == 200
    assert cliente.post("/v1/describe", files=_arquivo(), headers={"CF-Connecting-IP": "lixo2"}).status_code == 429


def test_health_informa_origem_do_ip_sem_expor_dados(criar):
    cliente, _ = criar(client_ip_headers="cf-connecting-ip")
    corpo = cliente.get("/health", headers={"CF-Connecting-IP": "198.51.100.7"}).json()
    assert corpo["ip_cliente_via"] == "cf-connecting-ip"
    assert "198.51.100.7" not in str(corpo)
    assert "imagens_em_cache" not in corpo


def test_limitador_tem_memoria_limitada():
    limitador = LimitadorRequisicoes(maximo=5, janela_segundos=60, max_clientes=100)
    for i in range(1000):
        limitador.permitir(f"ip:{i}")
    assert len(limitador) <= 100


# --- 2. Teto diário global -------------------------------------------------------------------

def test_teto_diario_global(criar):
    cliente, provedor = criar(daily_limit=2, rate_limit_requests=100)
    assert cliente.post("/v1/describe", files=_arquivo(cor=(1, 1, 1))).status_code == 200
    assert cliente.post("/v1/describe", files=_arquivo(cor=(2, 2, 2))).status_code == 200
    r = cliente.post("/v1/describe", files=_arquivo(cor=(3, 3, 3)))
    assert r.status_code == 503 and "limite de descrições de hoje" in r.json()["erro"]
    # Imagem já em cache continua funcionando e não gasta cota
    assert cliente.post("/v1/describe", files=_arquivo(cor=(1, 1, 1))).json()["cache"] is True
    assert provedor.chamadas == 2


# --- 3. Tamanho do envio e "decompression bomb" ----------------------------------------------

def test_content_length_gigante_recusado_antes_de_ler(criar):
    cliente, _ = criar(max_upload_mb=1)
    r = cliente.post(
        "/v1/describe",
        content=b"x" * 10,
        headers={"Content-Type": "multipart/form-data; boundary=abc", "Content-Length": str(500 * 1024 * 1024)},
    )
    assert r.status_code == 413


def test_corpo_chunked_acima_do_limite(criar):
    cliente, _ = criar(max_upload_mb=1)

    def blocos():
        for _ in range(40):
            yield b"0" * (64 * 1024)  # 2,5 MB no total, sem Content-Length

    r = cliente.post("/v1/describe", content=blocos(), headers={"Content-Type": "multipart/form-data; boundary=abc"})
    assert r.status_code == 413
    assert "erro" in r.json()


def test_decompression_bomb_recusada_sem_decodificar(criar):
    cliente, _ = criar()
    buf = io.BytesIO()
    Image.new("L", (6000, 5000)).save(buf, "PNG")  # 30 MP num arquivo de poucos KB
    assert len(buf.getvalue()) < 200_000
    r = cliente.post("/v1/describe", files={"imagem": ("bomba.png", buf.getvalue(), "image/png")})
    assert r.status_code == 422
    assert "resolução grande demais" in r.json()["erro"]


# --- 4. SSRF ---------------------------------------------------------------------------------

@pytest.fixture
def dns_falso(monkeypatch):
    def _apontar(ip):
        familia = socket.AF_INET6 if ":" in ip else socket.AF_INET
        monkeypatch.setattr(
            image_utils.socket, "getaddrinfo", lambda *a, **k: [(familia, socket.SOCK_STREAM, 6, "", (ip, 443))]
        )

    return _apontar


@pytest.mark.parametrize(
    "ip",
    ["127.0.0.1", "10.1.2.3", "169.254.169.254", "::1", "::ffff:127.0.0.1", "64:ff9b::a9fe:a9fe", "2002:a00:1::1", "fd00::1"],
)
def test_dns_para_endereco_interno_bloqueado(dns_falso, ip):
    dns_falso(ip)
    with pytest.raises(ErroImagem, match="interno"):
        _validar_url_publica("https://parece-publico.exemplo.com/foto.jpg")


@pytest.mark.parametrize(
    "url",
    ["https://exemplo.com:8080/a.jpg", "http://exemplo.com:22/", "https://usuario:senha@exemplo.com/a.jpg", "gopher://exemplo.com/"],
)
def test_urls_suspeitas_recusadas(dns_falso, url):
    dns_falso("93.184.215.14")
    with pytest.raises(ErroImagem):
        _validar_url_publica(url)


def test_url_publica_valida_passa(dns_falso):
    dns_falso("93.184.215.14")
    _validar_url_publica("https://exemplo.com/foto.jpg")


@pytest.mark.parametrize("par", [("10.0.0.9", 443), ("127.0.0.1", 80), ("::ffff:192.168.0.1", 443, 0, 0)])
def test_anti_dns_rebinding_confere_ip_conectado(par):
    stream = SimpleNamespace(get_extra_info=lambda chave: par if chave == "server_addr" else None)
    with pytest.raises(ErroImagem, match="interno"):
        _conferir_ip_conectado(SimpleNamespace(extensions={"network_stream": stream}))


def test_og_image_de_pagina_de_noticia():
    html = b'<html><head><meta property="og:image" content="/fotos/capa.jpg?w=1200&amp;h=630"></head></html>'
    assert _extrair_og_image(html, "https://noticias.exemplo.com/f1/materia") == (
        "https://noticias.exemplo.com/fotos/capa.jpg?w=1200&h=630"
    )
    assert _extrair_og_image(b"<html><body>sem imagem</body></html>", "https://x.com/") is None


# --- 5. Cabeçalhos de segurança --------------------------------------------------------------

def test_cabecalhos_de_seguranca(criar):
    cliente, _ = criar()
    demo = cliente.get("/demo/")
    assert demo.headers["x-content-type-options"] == "nosniff"
    assert demo.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in demo.headers["content-security-policy"]
    docs = cliente.get("/docs")
    assert docs.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" not in docs.headers  # o Swagger usa CDN


# --- 6. Respostas sem vazamento de detalhes internos ------------------------------------------

def test_erro_de_validacao_nao_ecoa_o_valor_enviado(criar):
    cliente, _ = criar()
    r = cliente.post("/v1/describe", files={"imagem": ("a.png", _png(20, 20), "image/png")}, data={"idioma": "x" * 5000})
    assert r.status_code == 422
    assert "x" * 100 not in r.text


def test_saida_do_modelo_higienizada():
    d = Descricao(alt="Gato‮​ malhado" + "a" * 500, descricao_longa="ok\x00\x07")
    assert "‮" not in d.alt and "​" not in d.alt
    assert len(d.alt) <= 300 and d.alt.endswith("…")
    assert d.descricao_longa == "ok"
