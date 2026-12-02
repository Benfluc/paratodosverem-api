"""Interface comum dos provedores de visão. Para adicionar um provedor, implemente Provedor."""

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..schemas import Descricao, Uso


class ErroProvedor(Exception):
    """Falha ao chamar o modelo ou ao interpretar a resposta.

    `temporario=True` indica sobrecarga ou cota momentânea do provedor: vale tentar de novo.
    """

    def __init__(self, mensagem: str, temporario: bool = False):
        super().__init__(mensagem)
        self.temporario = temporario


@dataclass
class ResultadoProvedor:
    descricao: Descricao
    uso: Uso
    modelo: str | None = None  # modelo que de fato respondeu (pode ser um reserva)


class Provedor(ABC):
    nome: str
    modelo: str

    @abstractmethod
    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        """Recebe a imagem já normalizada (JPEG) e devolve a descrição validada."""


def extrair_json(texto: str) -> Descricao:
    """Interpreta a resposta do modelo, tolerando cercas ```json``` ou texto em volta."""
    texto = texto.strip()
    cerca = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", texto, re.DOTALL)
    if cerca:
        texto = cerca.group(1)
    else:
        inicio, fim = texto.find("{"), texto.rfind("}")
        if inicio == -1 or fim == -1:
            raise ErroProvedor("O modelo não devolveu JSON.")
        texto = texto[inicio : fim + 1]
    try:
        dados = json.loads(texto)
        descricao = Descricao.model_validate(dados)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ErroProvedor(f"Resposta do modelo fora do formato esperado: {exc}") from exc

    if descricao.decorativa:
        descricao.alt = ""
    return descricao
