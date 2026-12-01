"""Provedor Anthropic Claude (pago). Basta definir PROVIDER=anthropic e ANTHROPIC_API_KEY."""

import base64

import anthropic

from ..schemas import Uso
from .base import ErroProvedor, Provedor, ResultadoProvedor, extrair_json


class ProvedorAnthropic(Provedor):
    nome = "anthropic"

    def __init__(self, api_key: str, modelo: str):
        if not api_key:
            raise ErroProvedor("ANTHROPIC_API_KEY não configurada.")
        self.modelo = modelo
        self._cliente = anthropic.Anthropic(api_key=api_key)

    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        try:
            resposta = self._cliente.messages.create(
                model=self.modelo,
                max_tokens=1024,
                system=system,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": base64.b64encode(imagem_jpeg).decode("ascii"),
                                },
                            },
                            {"type": "text", "text": pedido},
                        ],
                    }
                ],
            )
        except Exception as exc:
            raise ErroProvedor(f"Falha ao chamar o Claude: {exc}") from exc

        texto = "".join(b.text for b in resposta.content if getattr(b, "type", "") == "text")
        uso = Uso(
            tokens_entrada=resposta.usage.input_tokens,
            tokens_saida=resposta.usage.output_tokens,
        )
        return ResultadoProvedor(descricao=extrair_json(texto), uso=uso)
