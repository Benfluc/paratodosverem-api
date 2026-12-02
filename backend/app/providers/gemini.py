"""Provedor Google Gemini (tem plano gratuito, ideal para demonstração).

Atenção: no plano gratuito, o Google usa os dados enviados para melhorar seus produtos.
Use apenas imagens próprias ou de bancos livres na demonstração.

Resiliência: o plano gratuito às vezes responde 503 ("high demand") ou 429 (cota). Nesses
casos o provedor tenta de novo com espera crescente e, se o modelo principal continuar
indisponível, passa para os modelos reservas (GEMINI_FALLBACK_MODELS).
"""

import time

from google import genai
from google.genai import errors, types

from ..schemas import Uso
from .base import ErroProvedor, Provedor, ResultadoProvedor, extrair_json

# Códigos que indicam problema momentâneo do lado do Google: vale tentar de novo ou trocar de modelo
_TEMPORARIOS = {429, 500, 503, 504}


class ProvedorGemini(Provedor):
    nome = "gemini"

    def __init__(
        self,
        api_key: str,
        modelo: str,
        reservas: list[str] | None = None,
        tentativas: int = 2,
        espera_inicial: float = 1.5,
        cliente=None,
    ):
        if not api_key and cliente is None:
            raise ErroProvedor("GEMINI_API_KEY não configurada.")
        self.modelo = modelo
        self.reservas = [m for m in (reservas or []) if m and m != modelo]
        self.tentativas = max(1, tentativas)
        self.espera_inicial = espera_inicial
        self._cliente = cliente or genai.Client(api_key=api_key)

    def _chamar(self, modelo: str, imagem_jpeg: bytes, pedido: str, system: str):
        return self._cliente.models.generate_content(
            model=modelo,
            contents=[types.Part.from_bytes(data=imagem_jpeg, mime_type="image/jpeg"), pedido],
            config=types.GenerateContentConfig(
                system_instruction=system,
                response_mime_type="application/json",
                temperature=0.2,
                max_output_tokens=1024,
            ),
        )

    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        ultimo_erro: errors.APIError | None = None

        for indice, modelo in enumerate([self.modelo, *self.reservas]):
            # O modelo principal ganha novas tentativas; os reservas, uma tentativa cada
            tentativas = self.tentativas if indice == 0 else 1
            for tentativa in range(tentativas):
                try:
                    resposta = self._chamar(modelo, imagem_jpeg, pedido, system)
                except errors.APIError as exc:
                    if exc.code not in _TEMPORARIOS:
                        raise ErroProvedor(f"O Gemini recusou o pedido ({exc.code}): {exc.message}") from exc
                    ultimo_erro = exc
                    if tentativa + 1 < tentativas:
                        time.sleep(self.espera_inicial * (2**tentativa))
                    continue
                except Exception as exc:  # rede, timeout etc.
                    raise ErroProvedor(f"Falha de conexão com o Gemini: {exc.__class__.__name__}") from exc

                return self._converter(resposta, modelo)

        if ultimo_erro is not None and ultimo_erro.code == 429:
            mensagem = (
                "A cota gratuita do Gemini foi atingida por agora. "
                "Tente de novo em alguns minutos."
            )
        else:
            mensagem = (
                "O Gemini está sobrecarregado no momento (instabilidade do Google, não da sua imagem). "
                "Tente de novo em alguns segundos."
            )
        raise ErroProvedor(mensagem, temporario=True) from ultimo_erro

    @staticmethod
    def _converter(resposta, modelo: str) -> ResultadoProvedor:
        meta = resposta.usage_metadata
        uso = Uso()
        if meta is not None:
            saida = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
            uso = Uso(tokens_entrada=meta.prompt_token_count, tokens_saida=saida)
        return ResultadoProvedor(descricao=extrair_json(resposta.text or ""), uso=uso, modelo=modelo)
