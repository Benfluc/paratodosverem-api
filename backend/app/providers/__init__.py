"""Fábrica de provedores: escolhe o provedor pela variável PROVIDER."""

from ..config import Settings
from .base import ErroProvedor, Provedor, ResultadoProvedor


def criar_provedor(settings: Settings) -> Provedor:
    nome = settings.provider.lower().strip()
    if nome == "gemini":
        from .gemini import ProvedorGemini

        return ProvedorGemini(
            settings.gemini_api_key,
            settings.gemini_model,
            reservas=settings.gemini_fallback_list,
            timeout_segundos=settings.provider_timeout_seconds,
        )
    if nome == "anthropic":
        from .anthropic_provider import ProvedorAnthropic

        return ProvedorAnthropic(
            settings.anthropic_api_key, settings.anthropic_model, timeout_segundos=settings.provider_timeout_seconds
        )
    if nome == "mock":
        from .mock import ProvedorMock

        return ProvedorMock()
    raise ErroProvedor(f"Provedor desconhecido: {settings.provider!r} (use gemini, anthropic ou mock)")


__all__ = ["criar_provedor", "ErroProvedor", "Provedor", "ResultadoProvedor"]
