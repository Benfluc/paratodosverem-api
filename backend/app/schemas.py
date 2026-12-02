"""Modelos de dados da API."""

import re

from pydantic import BaseModel, Field, field_validator

# Caracteres de controle (exceto quebra de linha e tabulação) e marcas invisíveis de direção,
# que poderiam esconder ou embaralhar texto vindo do modelo (ex.: por injeção via imagem)
_INVISIVEIS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]")
_LIMITES = {"alt": 300, "descricao_longa": 2000, "texto_na_imagem": 2000}


class Descricao(BaseModel):
    """O que o modelo de visão devolve (validado antes de chegar ao cliente)."""

    alt: str = Field(default="", description="Texto alternativo curto (até ~125 caracteres)")
    descricao_longa: str = Field(default="", description="Descrição detalhada, no estilo #ParaTodosVerem")
    contem_texto: bool = Field(default=False, description="A imagem contém texto legível?")
    texto_na_imagem: str = Field(default="", description="Transcrição do texto presente na imagem")
    decorativa: bool = Field(default=False, description="Imagem puramente decorativa (deve receber alt vazio)?")

    # Modelos às vezes devolvem null (ou omitem o campo) quando "não há nada": tratamos como vazio.
    @field_validator("alt", "descricao_longa", "texto_na_imagem", mode="before")
    @classmethod
    def _texto_nulo_vira_vazio(cls, valor):
        return "" if valor is None else valor

    # O texto vem de um modelo de IA e pode ter sido manipulado por texto escrito na própria
    # imagem: limpamos caracteres invisíveis e limitamos o tamanho antes de devolver ao site.
    @field_validator("alt", "descricao_longa", "texto_na_imagem", mode="after")
    @classmethod
    def _higienizar(cls, valor: str, info):
        valor = _INVISIVEIS.sub("", valor).strip()
        limite = _LIMITES[info.field_name]
        return valor if len(valor) <= limite else valor[: limite - 1].rstrip() + "…"

    @field_validator("contem_texto", "decorativa", mode="before")
    @classmethod
    def _booleano_nulo_vira_falso(cls, valor):
        return False if valor is None else valor


class Uso(BaseModel):
    tokens_entrada: int | None = None
    tokens_saida: int | None = None


class Etapas(BaseModel):
    """Tempo gasto em cada etapa, em ms: mostra se a demora é da imagem ou da IA."""

    obter_imagem: int = 0
    preparar_imagem: int = 0
    modelo_ia: int = 0


class RespostaDescricao(Descricao):
    provedor: str
    modelo: str
    cache: bool
    tempo_ms: int
    etapas_ms: Etapas = Etapas()
    uso: Uso
