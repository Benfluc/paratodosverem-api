"""Limite de requisições por janela deslizante, em memória.

Suficiente para uma demonstração com um único processo. Em produção, com várias instâncias,
troque por Redis (ou pelo limitador do provedor de hospedagem).
"""

import threading
import time
from collections import defaultdict, deque


class LimitadorRequisicoes:
    def __init__(self, maximo: int, janela_segundos: int):
        self.maximo = maximo
        self.janela = janela_segundos
        self._eventos: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def permitir(self, cliente: str) -> tuple[bool, int]:
        """Registra a tentativa. Devolve (permitido, segundos até liberar)."""
        agora = time.monotonic()
        with self._lock:
            fila = self._eventos[cliente]
            while fila and agora - fila[0] >= self.janela:
                fila.popleft()
            if len(fila) >= self.maximo:
                espera = int(self.janela - (agora - fila[0])) + 1
                return False, espera
            fila.append(agora)
            return True, 0
