"""Testa as novas tentativas e os modelos reservas do Gemini, sem chamar o Google."""

from types import SimpleNamespace

import pytest
from google.genai import errors

from app.providers.base import ErroProvedor
from app.providers.gemini import ProvedorGemini

JSON_OK = (
    '{"alt":"Gato malhado sentado sobre um muro","descricao_longa":"Gato rajado de olhos verdes.",'
    '"contem_texto":false,"texto_na_imagem":null,"decorativa":false}'
)


def _erro(codigo: int, status: str):
    classe = errors.ServerError if codigo >= 500 else errors.ClientError
    return classe(codigo, {"error": {"code": codigo, "message": "simulado", "status": status}})


SOBRECARGA = _erro(503, "UNAVAILABLE")
COTA = _erro(429, "RESOURCE_EXHAUSTED")
CHAVE_INVALIDA = _erro(400, "INVALID_ARGUMENT")
RETIRADO = _erro(404, "NOT_FOUND")


class ClienteFalso:
    """Devolve, em ordem, os itens do roteiro: exceção (levanta) ou texto JSON (responde)."""

    def __init__(self, roteiro):
        self.roteiro = list(roteiro)
        self.modelos_chamados = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.modelos_chamados.append(model)
        item = self.roteiro.pop(0)
        if isinstance(item, Exception):
            raise item
        meta = SimpleNamespace(prompt_token_count=1300, candidates_token_count=120, thoughts_token_count=None)
        return SimpleNamespace(text=item, usage_metadata=meta)


def _provedor(roteiro, reservas=("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")):
    cliente = ClienteFalso(roteiro)
    provedor = ProvedorGemini(
        "", "gemini-3.5-flash", reservas=list(reservas), tentativas=2, espera_inicial=0, cliente=cliente
    )
    return provedor, cliente


def test_sucesso_direto():
    provedor, cliente = _provedor([JSON_OK])
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert r.modelo == "gemini-3.5-flash"
    assert r.uso.tokens_entrada == 1300
    assert cliente.modelos_chamados == ["gemini-3.5-flash"]


def test_503_tenta_de_novo_no_mesmo_modelo():
    provedor, cliente = _provedor([SOBRECARGA, JSON_OK])
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert r.modelo == "gemini-3.5-flash"
    assert cliente.modelos_chamados == ["gemini-3.5-flash", "gemini-3.5-flash"]


def test_503_persistente_usa_modelo_reserva():
    provedor, cliente = _provedor([SOBRECARGA, SOBRECARGA, JSON_OK])
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert r.modelo == "gemini-3.1-flash-lite"
    assert r.descricao.alt.startswith("Gato")
    assert cliente.modelos_chamados == ["gemini-3.5-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite"]


def test_tudo_sobrecarregado_vira_erro_temporario_amigavel():
    provedor, _ = _provedor([SOBRECARGA] * 4)
    with pytest.raises(ErroProvedor) as info:
        provedor.descrever(b"jpeg", "pedido", "system")
    assert info.value.temporario is True
    assert "sobrecarregado" in str(info.value)
    assert "{'error'" not in str(info.value)  # nada de JSON cru para o usuário


def test_cota_esgotada_tem_mensagem_propria():
    provedor, _ = _provedor([COTA] * 4)
    with pytest.raises(ErroProvedor) as info:
        provedor.descrever(b"jpeg", "pedido", "system")
    assert info.value.temporario is True
    assert "cota" in str(info.value)


def test_erro_definitivo_nao_tenta_de_novo():
    provedor, cliente = _provedor([CHAVE_INVALIDA, JSON_OK])
    with pytest.raises(ErroProvedor) as info:
        provedor.descrever(b"jpeg", "pedido", "system")
    assert info.value.temporario is False
    assert cliente.modelos_chamados == ["gemini-3.5-flash"]


def test_api_devolve_503_com_retry_after(tmp_path):
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.main import create_app
    from tests.test_api import _png

    provedor, _ = _provedor([SOBRECARGA] * 4)
    settings = Settings(_env_file=None, provider="gemini", cache_path=str(tmp_path / "c.db"))
    cliente = TestClient(create_app(settings, provedor))
    r = cliente.post("/v1/describe", files={"imagem": ("gato.png", _png(80, 80), "image/png")})
    assert r.status_code == 503
    assert r.headers["Retry-After"] == "15"
    assert "sobrecarregado" in r.json()["erro"]


def test_modelo_retirado_404_pula_para_o_proximo():
    # Erro real visto em 02/12/2026: gemini-2.5-flash "no longer available to new users"
    provedor, cliente = _provedor([SOBRECARGA, SOBRECARGA, RETIRADO, JSON_OK])
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert r.modelo == "gemini-3.5-flash-lite"
    assert cliente.modelos_chamados[-2:] == ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]


def test_todos_retirados_vira_erro_de_configuracao_nao_temporario():
    provedor, _ = _provedor([RETIRADO] * 3)
    with pytest.raises(ErroProvedor) as info:
        provedor.descrever(b"jpeg", "pedido", "system")
    assert info.value.temporario is False
    assert "configurado" in str(info.value)


def test_mensagem_do_google_nunca_chega_ao_usuario():
    erro = errors.ClientError(400, {"error": {"code": 400, "message": "API key not valid. Key AIzaSyFAKE", "status": "INVALID_ARGUMENT"}})
    provedor, _ = _provedor([erro])
    with pytest.raises(ErroProvedor) as info:
        provedor.descrever(b"jpeg", "pedido", "system")
    assert "AIza" not in str(info.value) and "API key" not in str(info.value)


def test_reservas_padrao_nao_usam_modelos_restritos():
    from app.config import Settings

    reservas = Settings(_env_file=None).gemini_fallback_list
    assert not any(m.startswith("gemini-2.") for m in reservas)


# --- Lentidão na 2ª imagem (02/12/2026): o modelo ocupado era retentado a cada pedido ---------

def test_segundo_pedido_pula_modelo_sem_cota():
    provedor, cliente = _provedor([COTA, JSON_OK, JSON_OK])
    provedor.descrever(b"jpeg", "pedido", "system")
    assert cliente.modelos_chamados == ["gemini-3.5-flash", "gemini-3.1-flash-lite"]  # 429: sem repetir
    cliente.modelos_chamados.clear()
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert cliente.modelos_chamados == ["gemini-3.1-flash-lite"]  # vai direto ao reserva
    assert r.modelo == "gemini-3.1-flash-lite"


def test_modelo_sobrecarregado_fica_em_pausa():
    provedor, cliente = _provedor([SOBRECARGA, SOBRECARGA, JSON_OK, JSON_OK])
    provedor.descrever(b"jpeg", "pedido", "system")
    cliente.modelos_chamados.clear()
    provedor.descrever(b"jpeg", "pedido", "system")
    assert cliente.modelos_chamados == ["gemini-3.1-flash-lite"]


def test_pausa_expira_e_principal_volta(monkeypatch):
    import app.providers.gemini as modulo

    agora = [1000.0]
    monkeypatch.setattr(modulo.time, "monotonic", lambda: agora[0])
    provedor, cliente = _provedor([COTA, JSON_OK, JSON_OK])
    provedor.descrever(b"jpeg", "pedido", "system")
    agora[0] += 61  # passou a pausa de 60 s da cota por minuto
    cliente.modelos_chamados.clear()
    r = provedor.descrever(b"jpeg", "pedido", "system")
    assert r.modelo == "gemini-3.5-flash"


def test_todos_em_pausa_ainda_tenta():
    provedor, cliente = _provedor([COTA, COTA, COTA, JSON_OK])
    with pytest.raises(ErroProvedor):
        provedor.descrever(b"jpeg", "pedido", "system")
    r = provedor.descrever(b"jpeg", "pedido", "system")  # todos pausados: tenta mesmo assim
    assert r.modelo == "gemini-3.5-flash"
