"""Provedor Google Gemini (tem plano gratuito, ideal para demonstração).

Atenção: no plano gratuito, o Google usa os dados enviados para melhorar seus produtos.
Use apenas imagens próprias ou de bancos livres na demonstração.
"""

from google import genai
from google.genai import types

from ..schemas import Uso
from .base import ErroProvedor, Provedor, ResultadoProvedor, extrair_json


class ProvedorGemini(Provedor):
    nome = "gemini"

    def __init__(self, api_key: str, modelo: str):
        if not api_key:
            raise ErroProvedor("GEMINI_API_KEY não configurada.")
        self.modelo = modelo
        self._cliente = genai.Client(api_key=api_key)

    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        try:
            resposta = self._cliente.models.generate_content(
                model=self.modelo,
                contents=[
                    types.Part.from_bytes(data=imagem_jpeg, mime_type="image/jpeg"),
                    pedido,
                ],
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    temperature=0.2,
                    max_output_tokens=1024,
                ),
            )
        except Exception as exc:  # erros de rede, cota, chave inválida etc.
            raise ErroProvedor(f"Falha ao chamar o Gemini: {exc}") from exc

        texto = resposta.text or ""
        meta = resposta.usage_metadata
        uso = Uso()
        if meta is not None:
            saida = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
            uso = Uso(tokens_entrada=meta.prompt_token_count, tokens_saida=saida)
        return ResultadoProvedor(descricao=extrair_json(texto), uso=uso)
