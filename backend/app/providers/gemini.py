"""Provedor Google Gemini (tem plano gratuito, ideal para demonstração).

Atenção: no plano gratuito, o Google usa os dados enviados para melhorar seus produtos.
Use apenas imagens próprias ou de bancos livres na demonstração.

Resiliência: o plano gratuito às vezes responde 503 ("high demand") ou 429 (cota), e modelos
antigos podem ser retirados para contas novas (404). Nesses casos o provedor tenta de novo e
passa para os modelos reservas (GEMINI_FALLBACK_MODELS).

Segurança: detalhes técnicos dos erros do Google vão só para o log do servidor; o usuário
recebe uma mensagem genérica em português.
"""

import logging
import threading
import time

from google import genai
from google.genai import errors, types

from ..schemas import Uso
from .base import ErroProvedor, Provedor, ResultadoProvedor, extrair_json

log = logging.getLogger("paratodosverem.gemini")

_TEMPORARIOS = {429, 500, 503, 504}  # problema momentâneo: tentar de novo / trocar de modelo
_MODELO_INDISPONIVEL = {404}  # modelo retirado ou inexistente para esta conta: pular para o próximo
# Por quanto tempo (s) evitar um modelo depois de cada tipo de falha. 0 = falha de conexão/timeout.
_PAUSA = {429: 60.0, 500: 20.0, 503: 20.0, 504: 20.0, 0: 20.0, 404: 3600.0}


class ProvedorGemini(Provedor):
    nome = "gemini"

    def __init__(
        self,
        api_key: str,
        modelo: str,
        reservas: list[str] | None = None,
        tentativas: int = 2,
        espera_inicial: float = 1.0,
        timeout_segundos: float = 30.0,
        cliente=None,
    ):
        if not api_key and cliente is None:
            raise ErroProvedor("Provedor de IA não configurado.")
        self.modelo = modelo
        self.reservas = [m for m in (reservas or []) if m and m != modelo]
        self.tentativas = max(1, tentativas)
        self.espera_inicial = espera_inicial
        self._pausados: dict[str, float] = {}
        self._lock = threading.Lock()
        self._cliente = cliente or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=int(timeout_segundos * 1000)),  # em ms
        )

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

    # --- "Disjuntor": lembra por um tempo que um modelo está ocupado -----------------------------
    # Sem isso, CADA pedido gastava segundos tentando de novo um modelo que acabou de recusar
    # (ex.: cota por minuto esgotada) antes de chegar ao reserva.

    def _pausar(self, modelo: str, codigo: int) -> None:
        segundos = _PAUSA.get(codigo, 20.0)
        with self._lock:
            self._pausados[modelo] = time.monotonic() + segundos
        log.info("Modelo %s em pausa por %.0fs (código %s)", modelo, segundos, codigo)

    def _liberar(self, modelo: str) -> None:
        with self._lock:
            self._pausados.pop(modelo, None)

    def _em_pausa(self, modelo: str) -> bool:
        with self._lock:
            ate = self._pausados.get(modelo)
        return ate is not None and time.monotonic() < ate

    def modelos_em_ordem(self) -> list[str]:
        todos = [self.modelo, *self.reservas]
        livres = [m for m in todos if not self._em_pausa(m)]
        # Todos em pausa: tenta a lista inteira mesmo assim (melhor que recusar sem tentar)
        return livres or todos

    def descrever(self, imagem_jpeg: bytes, pedido: str, system: str) -> ResultadoProvedor:
        codigos: list[int] = []

        for modelo in self.modelos_em_ordem():
            tentativas = self.tentativas if modelo == self.modelo else 1
            for tentativa in range(tentativas):
                try:
                    resposta = self._chamar(modelo, imagem_jpeg, pedido, system)
                except errors.APIError as exc:
                    log.warning("Gemini %s respondeu %s %s: %s", modelo, exc.code, exc.status, exc.message)
                    codigos.append(exc.code)
                    if exc.code not in _TEMPORARIOS and exc.code not in _MODELO_INDISPONIVEL:
                        # 400/401/403: chave inválida, pedido recusado etc. Detalhe só no log.
                        raise ErroProvedor(
                            "O serviço de IA recusou o pedido. Se o problema continuar, avise o "
                            "responsável pelo site."
                        ) from exc
                    # 404 (retirado) e 429 (cota por minuto): repetir não adianta, vai direto ao próximo.
                    # 5xx: uma nova tentativa rápida, e só então pausa o modelo.
                    if exc.code in (429, *_MODELO_INDISPONIVEL) or tentativa + 1 >= tentativas:
                        self._pausar(modelo, exc.code)
                        break
                    time.sleep(self.espera_inicial * (2**tentativa))
                    continue
                except Exception as exc:  # rede, timeout etc.
                    log.warning("Falha de conexão com o Gemini (%s): %r", modelo, exc)
                    codigos.append(0)
                    self._pausar(modelo, 0)
                    break
                self._liberar(modelo)
                return self._converter(resposta, modelo)

        if codigos and all(c == 429 for c in codigos):
            mensagem = "A cota gratuita do serviço de IA foi atingida por agora. Tente de novo em alguns minutos."
        elif codigos and all(c in _MODELO_INDISPONIVEL for c in codigos):
            log.error("Nenhum modelo Gemini configurado está disponível: revise GEMINI_MODEL e GEMINI_FALLBACK_MODELS")
            raise ErroProvedor("O serviço de IA está mal configurado no momento. Avise o responsável pelo site.")
        else:
            mensagem = (
                "O serviço de IA está sobrecarregado no momento (instabilidade do Google, não da sua imagem). "
                "Tente de novo em alguns segundos."
            )
        raise ErroProvedor(mensagem, temporario=True)

    @staticmethod
    def _converter(resposta, modelo: str) -> ResultadoProvedor:
        meta = resposta.usage_metadata
        uso = Uso()
        if meta is not None:
            saida = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
            uso = Uso(tokens_entrada=meta.prompt_token_count, tokens_saida=saida)
        return ResultadoProvedor(descricao=extrair_json(resposta.text or ""), uso=uso, modelo=modelo)
