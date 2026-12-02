"""Leitura, validação e normalização de imagens, e download seguro por URL."""

import hashlib
import io
import ipaddress
import re
import socket
from html import unescape
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

# Limite global do Pillow como segunda barreira. A primeira é a checagem explícita em
# normalizar_imagem, porque entre 1x e 2x deste valor o Pillow só emite um aviso.
Image.MAX_IMAGE_PIXELS = 40_000_000


class ErroImagem(ValueError):
    """Imagem inválida, grande demais ou URL não permitida."""


def normalizar_imagem(dados: bytes, lado_maximo: int, max_pixels: int) -> bytes:
    """Valida a imagem e devolve um JPEG com o lado maior limitado a `lado_maximo`.

    O tamanho em pixels é conferido ANTES de decodificar: um PNG de poucos KB pode
    declarar dimensões enormes e ocupar centenas de MB de memória ("decompression bomb").
    """
    try:
        with Image.open(io.BytesIO(dados)) as img:
            largura, altura = img.size  # lido do cabeçalho, sem decodificar
            if largura * altura > max_pixels:
                raise ErroImagem(
                    f"Imagem com resolução grande demais ({largura}×{altura}). "
                    f"Máximo: {max_pixels / 1_000_000:g} megapixels."
                )
            if getattr(img, "is_animated", False):
                img.seek(0)  # GIF/WebP animado: usa só o primeiro quadro
            # JPEG: decodifica já reduzido (1/2, 1/4 ou 1/8), recurso nativo do formato.
            # Uma foto de celular de 12 MP fica muito mais leve, o que pesa no plano gratuito.
            if img.format == "JPEG":
                img.draft("RGB", (lado_maximo, lado_maximo))  # nunca menor que o tamanho final
            img.load()
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                fundo = Image.new("RGB", img.size, (255, 255, 255))
                fundo.paste(img, mask=img.split()[-1])
                img = fundo
            else:
                img = img.convert("RGB")
            # reducing_gap: reduz em blocos antes do filtro fino (mesma qualidade visível, bem mais rápido)
            img.thumbnail((lado_maximo, lado_maximo), Image.Resampling.BICUBIC, reducing_gap=2.0)
            saida = io.BytesIO()
            img.save(saida, format="JPEG", quality=85)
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
_PORTAS_PERMITIDAS = {80, 443}
_MAX_HTML_BYTES = 512 * 1024  # só o início da página, para achar a og:image
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_OG_IMAGE = re.compile(
    r"""<meta[^>]+(?:property|name)\s*=\s*["'](?:og:image(?::secure_url)?|twitter:image)["'][^>]*>""",
    re.IGNORECASE,
)
_CONTENT = re.compile(r"""content\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def _ip_publico(endereco: str) -> bool:
    """True só para endereços públicos, desembrulhando IPv6 que carrega um IPv4 dentro."""
    ip = ipaddress.ip_address(endereco.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        embutido = ip.ipv4_mapped or ip.sixtofour
        if embutido is None and ip in _NAT64:
            embutido = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embutido is not None:
            ip = embutido
    return ip.is_global and not ip.is_multicast


def _validar_url_publica(url: str) -> None:
    """Recusa esquemas não HTTP(S), portas incomuns e hosts que resolvem para endereços internos.

    Sem isso, alguém poderia pedir à API que "baixasse" http://localhost:8000/admin, o
    serviço de metadados da nuvem (169.254.169.254) ou usasse o servidor para varrer portas.
    """
    partes = urlparse(url)
    if partes.scheme not in ("http", "https") or not partes.hostname:
        raise ErroImagem("URL inválida: use http:// ou https://.")
    if partes.username or partes.password:
        raise ErroImagem("URL com usuário e senha não é aceita.")
    try:
        porta = partes.port or (443 if partes.scheme == "https" else 80)
    except ValueError as exc:
        raise ErroImagem("URL inválida.") from exc
    if porta not in _PORTAS_PERMITIDAS:
        raise ErroImagem("Só são aceitas URLs nas portas padrão (80 e 443).")
    try:
        enderecos = {info[4][0] for info in socket.getaddrinfo(partes.hostname, porta)}
    except socket.gaierror as exc:
        raise ErroImagem("Não foi possível encontrar o site da imagem.") from exc
    if not enderecos or not all(_ip_publico(e) for e in enderecos):
        raise ErroImagem("URL aponta para um endereço interno e foi recusada.")


def _conferir_ip_conectado(resposta: httpx.Response) -> None:
    """Anti-DNS-rebinding: confere o IP ao qual a conexão REALMENTE foi feita.

    Entre a validação do nome e a conexão, um DNS malicioso pode trocar o IP público por
    um interno. Aqui olhamos o socket já conectado, antes de ler qualquer byte do corpo.
    """
    stream = resposta.extensions.get("network_stream")
    endereco = stream.get_extra_info("server_addr") if stream is not None else None
    if not endereco or not _ip_publico(str(endereco[0])):
        raise ErroImagem("URL aponta para um endereço interno e foi recusada.")


def _ler_limitado(resposta: httpx.Response, limite: int, erro: str) -> bytes:
    corpo = bytearray()
    for bloco in resposta.iter_bytes():
        corpo.extend(bloco)
        if len(corpo) > limite:
            raise ErroImagem(erro)
    return bytes(corpo)


def _extrair_og_image(html: bytes, url_base: str) -> str | None:
    texto = html.decode("utf-8", errors="ignore")
    for meta in _OG_IMAGE.findall(texto):
        conteudo = _CONTENT.search(meta)
        if conteudo:
            return urljoin(url_base, unescape(conteudo.group(1).strip()))
    return None


def baixar_imagem(url: str, max_bytes: int, timeout: float = 10.0, _profundidade: int = 0) -> bytes:
    """Baixa a imagem validando cada redirecionamento, o IP conectado e o tamanho.

    Se a URL for de uma página (ex.: notícia), usa a imagem de destaque dela (og:image).
    """
    atual = url
    cabecalhos = {
        "User-Agent": "ParaTodosVerem-API/1.0 (+https://github.com/Benfluc/paratodosverem-api)",
        "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8,text/html;q=0.5",
    }
    # trust_env=False: nunca passar por proxy definido em variável de ambiente
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as cliente:
        for _ in range(_MAX_REDIRECTS + 1):
            _validar_url_publica(atual)
            with cliente.stream("GET", atual, headers=cabecalhos) as r:
                _conferir_ip_conectado(r)
                if r.is_redirect:
                    destino = r.headers.get("location")
                    if not destino:
                        raise ErroImagem("Redirecionamento sem destino.")
                    atual = urljoin(atual, destino)
                    continue
                if r.status_code in (401, 403):
                    raise ErroImagem(
                        "O site da imagem bloqueou o download automático. "
                        "Salve a imagem no computador e envie o arquivo."
                    )
                if r.status_code == 404:
                    raise ErroImagem("Imagem não encontrada nesse endereço (HTTP 404).")
                if r.status_code != 200:
                    raise ErroImagem(f"Não foi possível baixar a imagem (HTTP {r.status_code}).")

                tipo = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if tipo.startswith("text/html"):
                    if _profundidade > 0:
                        raise ErroImagem("A URL não aponta para uma imagem.")
                    html = _ler_limitado(r, _MAX_HTML_BYTES, "Página grande demais.")
                    og = _extrair_og_image(html, atual)
                    if not og:
                        raise ErroImagem(
                            "Esse endereço é de uma página, não de uma imagem. Clique com o botão "
                            "direito na imagem e escolha \"Copiar endereço da imagem\"."
                        )
                    return baixar_imagem(og, max_bytes, timeout, _profundidade + 1)
                if tipo and not tipo.startswith("image/"):
                    raise ErroImagem("A URL não aponta para uma imagem.")
                return _ler_limitado(r, max_bytes, "Imagem maior que o limite permitido.")
    raise ErroImagem("Redirecionamentos demais.")
