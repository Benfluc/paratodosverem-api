"""Limites de uso, em memória: por cliente (janela deslizante) e global (por dia).

Suficiente para uma demonstração com um único processo. Em produção, com várias instâncias,
troque por Redis (ou pelo limitador do provedor de hospedagem).
"""

import threading
import time
from collections import deque
from datetime import datetime, timezone


class LimitadorRequisicoes:
    """Janela deslizante por cliente, com memória limitada.

    Sem limpeza, um atacante que inventa milhões de identificadores encheria a memória.
    """

    def __init__(self, maximo: int, janela_segundos: int, max_clientes: int = 50_000):
        self.maximo = maximo
        self.janela = janela_segundos
        self.max_clientes = max_clientes
        self._eventos: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._ultima_limpeza = time.monotonic()

    def _limpar(self, agora: float) -> None:
        vencidos = [c for c, fila in self._eventos.items() if not fila or agora - fila[-1] >= self.janela]
        for cliente in vencidos:
            del self._eventos[cliente]
        self._ultima_limpeza = agora

    def permitir(self, cliente: str) -> tuple[bool, int]:
        """Registra a tentativa. Devolve (permitido, segundos até liberar)."""
        agora = time.monotonic()
        with self._lock:
            if agora - self._ultima_limpeza >= self.janela or len(self._eventos) >= self.max_clientes:
                self._limpar(agora)
            if cliente not in self._eventos and len(self._eventos) >= self.max_clientes:
                # Tabela cheia mesmo após a limpeza: sob ataque, falha fechado
                return False, self.janela
            fila = self._eventos.setdefault(cliente, deque())
            while fila and agora - fila[0] >= self.janela:
                fila.popleft()
            if len(fila) >= self.maximo:
                return False, int(self.janela - (agora - fila[0])) + 1
            fila.append(agora)
            return True, 0

    def __len__(self) -> int:
        return len(self._eventos)


class CotaDiaria:
    """Teto global de chamadas ao modelo por dia (UTC), somando todos os clientes.

    Protege a cota gratuita (e a fatura, num provedor pago) mesmo contra quem distribui
    pedidos entre muitos IPs. Acertos de cache não contam. maximo=0 desliga o teto.
    """

    def __init__(self, maximo: int):
        self.maximo = maximo
        self._dia = self._hoje()
        self._usadas = 0
        self._lock = threading.Lock()

    @staticmethod
    def _hoje() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def consumir(self) -> bool:
        if self.maximo <= 0:
            return True
        with self._lock:
            hoje = self._hoje()
            if hoje != self._dia:
                self._dia, self._usadas = hoje, 0
            if self._usadas >= self.maximo:
                return False
            self._usadas += 1
            return True

    def devolver(self) -> None:
        """Estorna uma unidade quando a chamada ao modelo nem chegou a ser atendida."""
        with self._lock:
            self._usadas = max(0, self._usadas - 1)
