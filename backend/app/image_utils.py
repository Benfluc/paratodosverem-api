"""Leitura, validação e normalização de imagens, e download seguro por URL."""

import hashlib
import io
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError


class ErroImagem(ValueError):
    """Imagem inválida, grande demais ou URL não permitida."""


def normalizar_imagem(dados: bytes, lado_maximo: int, max_pixels: int) -> bytes:
    """Valida a imagem e devolve um JPEG com o lado maior limitado a `lado_maximo`.

    Reduzir a imagem antes de enviar ao modelo corta tokens (e custo) sem prejudicar a
    descrição. Transparência é preenchida com branco; a orientação EXIF é aplicada.
    """
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(io.BytesIO(dados)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)
            if getattr(img, "is_animated", False):
                img.seek(0)  # GIF/WebP animado: usa o primeiro quadro
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                fundo = Image.new("RGB", img.size, (255, 255, 255))
                fundo.paste(img, mask=img.split()[-1])
                img = fundo
            else:
                img = img.convert("RGB")
            img.thumbnail((lado_maximo, lado_maximo), Image.Resampling.LANCZOS)
            saida = io.BytesIO()
            img.save(saida, format="JPEG", quality=85, optimize=True)
            return saida.getvalue()
    except Image.DecompressionBombError as exc:
        raise ErroImagem("Imagem com resolução grande demais.") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ErroImagem("Arquivo não é uma imagem válida (use JPEG, PNG, WebP ou GIF).") from exc


def hash_bytes(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


# ---------------------------------------------------------------------------
# Download por URL com proteção contra SSRF
# ---------------------------------------------------------------------------

_MAX_REDIRECTS = 3


def _validar_url_publica(url: str) -> None:
    """Recusa esquemas não HTTP(S) e hosts que resolvem para endereços internos.

    Sem isso, alguém poderia pedir à API que "baixasse" http://localhost:8000/admin ou o
    serviço de metadados da nuvem (169.254.169.254).
    """
    partes = urlparse(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErroImagem("URL inválida: use http:// ou https://.")
    try:
        enderecos = {info[4][0] for info in socket.getaddrinfo(partes.hostname, None)}
    except socket.gaierror as exc:
        raise ErroImagem("Não foi possível resolver o endereço da imagem.") from exc
    for endereco in enderecos:
        ip = ipaddress.ip_address(endereco.split("%")[0])
        if not ip.is_global:
            raise ErroImagem("URL aponta para um endereço interno e foi recusada.")


def baixar_imagem(url: str, max_bytes: int, timeout: float = 10.0) -> bytes:
    """Baixa a imagem validando cada redirecionamento e limitando o tamanho."""
    atual = url
    with httpx.Client(timeout=timeout, follow_redirects=False) as cliente:
        for _ in range(_MAX_REDIRECTS + 1):
            _validar_url_publica(atual)
            with cliente.stream("GET", atual, headers={"User-Agent": "ParaTodosVerem-API/1.0"}) as r:
                if r.is_redirect:
                    destino = r.headers.get("location")
                    if not destino:
                        raise ErroImagem("Redirecionamento sem destino.")
                    atual = urljoin(atual, destino)
                    continue
                if r.status_code != 200:
                    raise ErroImagem(f"Não foi possível baixar a imagem (HTTP {r.status_code}).")
                tipo = r.headers.get("content-type", "")
                if tipo and not tipo.startswith("image/"):
                    raise ErroImagem("A URL não aponta para uma imagem.")
                corpo = bytearray()
                for bloco in r.iter_bytes():
                    corpo.extend(bloco)
                    if len(corpo) > max_bytes:
                        raise ErroImagem("Imagem maior que o limite permitido.")
                return bytes(corpo)
    raise ErroImagem("Redirecionamentos demais.")
