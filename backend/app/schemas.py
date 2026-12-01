"""Modelos de dados da API."""

from pydantic import BaseModel, Field


class Descricao(BaseModel):
    """O que o modelo de visão devolve (validado antes de chegar ao cliente)."""

    alt: str = Field(description="Texto alternativo curto (até ~125 caracteres)")
    descricao_longa: str = Field(description="Descrição detalhada, no estilo #ParaTodosVerem")
    contem_texto: bool = Field(description="A imagem contém texto legível?")
    texto_na_imagem: str = Field(default="", description="Transcrição do texto presente na imagem")
    decorativa: bool = Field(description="Imagem puramente decorativa (deve receber alt vazio)?")


class Uso(BaseModel):
    tokens_entrada: int | None = None
    tokens_saida: int | None = None


class RespostaDescricao(Descricao):
    provedor: str
    modelo: str
    cache: bool
    tempo_ms: int
    uso: Uso
