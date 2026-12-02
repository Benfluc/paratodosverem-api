"""Configuração da aplicação, lida de variáveis de ambiente (ou do arquivo .env)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Provedor de visão: "gemini" (plano gratuito), "anthropic" (pago) ou "mock" (testes, sem IA)
    provider: str = "gemini"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    # Reservas usados quando o principal está sobrecarregado (503), sem cota (429) ou indisponível (404)
    gemini_fallback_models: str = "gemini-3.1-flash-lite,gemini-3.5-flash-lite"

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-5-5"

    # Tempo máximo de espera por resposta do modelo, em segundos
    provider_timeout_seconds: float = 30.0

    # Chaves de clientes aceitas no cabeçalho X-API-Key, separadas por vírgula.
    # Vazio = modo demonstração pública (sem chave, mas com limites).
    api_keys: str = ""

    # Origens autorizadas a chamar a API pelo navegador (CORS), separadas por vírgula.
    allowed_origins: str = "http://localhost:5500,http://127.0.0.1:5500"

    # De onde tirar o IP real do visitante, em ordem de preferência, separado por vírgula.
    # Vazio = IP da conexão (correto quando a API está exposta diretamente).
    # Atrás do Render/Cloudflare use "cf-connecting-ip,true-client-ip": esses cabeçalhos são
    # definidos pelo Cloudflare. NUNCA use x-forwarded-for, que o visitante pode forjar.
    client_ip_headers: str = ""

    # Limite por cliente (chave ou IP) dentro da janela, em segundos
    rate_limit_requests: int = 10
    rate_limit_window_seconds: int = 60
    # Teto global de chamadas ao modelo por dia (todos os clientes somados). 0 = sem teto.
    daily_limit: int = 300

    # Imagens
    max_upload_mb: float = 8.0
    max_image_side_px: int = 1024  # lado maior após redimensionar (reduz tokens e custo)
    max_image_pixels: int = 25_000_000  # 25 MP; acima disso a imagem é recusada antes de decodificar

    # Cache SQLite
    cache_path: str = "cache.sqlite3"
    cache_max_entries: int = 50_000

    @property
    def gemini_fallback_list(self) -> list[str]:
        return [m.strip() for m in self.gemini_fallback_models.split(",") if m.strip()]

    @property
    def api_keys_set(self) -> set[str]:
        return {k.strip() for k in self.api_keys.split(",") if k.strip()}

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def client_ip_headers_list(self) -> list[str]:
        cabecalhos = [h.strip().lower() for h in self.client_ip_headers.split(",") if h.strip()]
        return [h for h in cabecalhos if h not in ("x-forwarded-for", "forwarded")]

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)


@lru_cache
def get_settings() -> Settings:
    return Settings()
