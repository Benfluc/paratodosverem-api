"""Provedor falso, sem IA: usado nos testes e para desenvolver o front-end sem gastar cota."""

from PIL import Image
import io

from ..schemas import Descricao, Uso
from .base import Provedor, ResultadoProvedor


class ProvedorMock(Provedor):
    nome = "mock"
    modelo = "mock-1"

    def __init__(self):
        self.chamadas = 0

    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        self.chamadas += 1
        largura, altura = Image.open(io.BytesIO(imagem_jpeg)).size
        descricao = Descricao(
            alt=f"Imagem de teste com {largura}×{altura} pixels",
            descricao_longa=(
                "#ParaTodosVerem: descrição gerada pelo provedor de teste, sem IA. "
                "Configure PROVIDER=gemini para descrições reais."
            ),
            contem_texto=False,
            texto_na_imagem="",
            decorativa=False,
        )
        return ResultadoProvedor(descricao=descricao, uso=Uso(tokens_entrada=0, tokens_saida=0))
