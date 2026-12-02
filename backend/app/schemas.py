"""Modelos de dados da API."""

from pydantic import BaseModel, Field, field_validator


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

    @field_validator("contem_texto", "decorativa", mode="before")
    @classmethod
    def _booleano_nulo_vira_falso(cls, valor):
        return False if valor is None else valor


class Uso(BaseModel):
    tokens_entrada: int | None = None
    tokens_saida: int | None = None


class RespostaDescricao(Descricao):
    provedor: str
    modelo: str
    cache: bool
    tempo_ms: int
    uso: Uso
