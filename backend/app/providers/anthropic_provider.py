"""Provedor Anthropic Claude (pago). Basta definir PROVIDER=anthropic e ANTHROPIC_API_KEY."""

import base64
import logging

import anthropic

from ..schemas import Uso
from .base import ErroProvedor, Provedor, ResultadoProvedor, extrair_json

log = logging.getLogger("paratodosverem.anthropic")


class ProvedorAnthropic(Provedor):
    nome = "anthropic"

    def __init__(self, api_key: str, modelo: str, timeout_segundos: float = 30.0):
        if not api_key:
            raise ErroProvedor("Provedor de IA não configurado.")
        self.modelo = modelo
        self._cliente = anthropic.Anthropic(api_key=api_key, timeout=timeout_segundos, max_retries=2)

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
        except (anthropic.RateLimitError, anthropic.InternalServerError, anthropic.APIConnectionError) as exc:
            log.warning("Claude indisponível: %r", exc)
            raise ErroProvedor(
                "O serviço de IA está sobrecarregado no momento. Tente de novo em alguns segundos.",
                temporario=True,
            ) from exc
        except Exception as exc:
            log.warning("Claude recusou o pedido: %r", exc)
            raise ErroProvedor(
                "O serviço de IA recusou o pedido. Se o problema continuar, avise o responsável pelo site."
            ) from exc

        texto = "".join(b.text for b in resposta.content if getattr(b, "type", "") == "text")
        uso = Uso(tokens_entrada=resposta.usage.input_tokens, tokens_saida=resposta.usage.output_tokens)
        return ResultadoProvedor(descricao=extrair_json(texto), uso=uso, modelo=self.modelo)
