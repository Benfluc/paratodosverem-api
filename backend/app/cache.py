"""Cache das descrições em SQLite: a mesma imagem, com o mesmo contexto, nunca é paga duas vezes."""

import hashlib
import json
import sqlite3
import threading
import time

from .schemas import Descricao


class CacheDescricoes:
    def __init__(self, caminho: str, max_entradas: int = 50_000):
        self.max_entradas = max_entradas
        self._lock = threading.Lock()
        self._con = sqlite3.connect(caminho, check_same_thread=False)
        self._con.execute(
            """CREATE TABLE IF NOT EXISTS descricoes (
                   chave TEXT PRIMARY KEY,
                   resposta TEXT NOT NULL,
                   criado_em REAL NOT NULL
               )"""
        )
        self._con.commit()

    @staticmethod
    def montar_chave(
        hash_imagem: str, idioma: str, contexto: str | None, provedor: str, modelo: str, versao_prompt: str
    ) -> str:
        bruto = "|".join([hash_imagem, idioma, contexto or "", provedor, modelo, versao_prompt])
        return hashlib.sha256(bruto.encode("utf-8")).hexdigest()

    def obter(self, chave: str) -> Descricao | None:
        with self._lock:
            linha = self._con.execute("SELECT resposta FROM descricoes WHERE chave = ?", (chave,)).fetchone()
        return Descricao.model_validate(json.loads(linha[0])) if linha else None

    def salvar(self, chave: str, descricao: Descricao) -> None:
        with self._lock:
            self._con.execute(
                "INSERT OR REPLACE INTO descricoes (chave, resposta, criado_em) VALUES (?, ?, ?)",
                (chave, descricao.model_dump_json(), time.time()),
            )
            # Tamanho limitado: ao passar do máximo, apaga os 10% mais antigos (evita encher o disco)
            total = self._con.execute("SELECT COUNT(*) FROM descricoes").fetchone()[0]
            if total > self.max_entradas:
                excesso = total - self.max_entradas + max(1, self.max_entradas // 10)
                self._con.execute(
                    "DELETE FROM descricoes WHERE chave IN "
                    "(SELECT chave FROM descricoes ORDER BY criado_em ASC LIMIT ?)",
                    (excesso,),
                )
            self._con.commit()

    def total(self) -> int:
        with self._lock:
            return self._con.execute("SELECT COUNT(*) FROM descricoes").fetchone()[0]
