"""Read-only public web research with redirect and DNS-rebinding protection.

Every HTTP request resolves the destination once, rejects non-public addresses,
and connects to one of those exact IPs while retaining the original Host/SNI.
Redirects are handled explicitly and revalidated at every hop.
"""

from __future__ import annotations

import html
import http.client
import ipaddress
import re
import socket
import urllib.parse
from html.parser import HTMLParser

from .risk import EMAIL, private

LIMIT = 1_000_000
DOWNLOAD_LIMIT = 20_000_000
MAX_REDIRECTS = 5
MAX_URL = 4096
PHONE = re.compile(r"(?<![\w])(?:\+?\d{1,3}[ .()/-]?)?(?:\d[ .()/-]?){8,12}(?![\w])")
AGENT = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Freefall/10.1",
    "Accept": "text/html,application/xhtml+xml,application/pdf,*/*;q=0.8",
    "Accept-Encoding": "identity",
    "Connection": "close",
}


def _url_parts(url: str) -> tuple[urllib.parse.SplitResult, str, int]:
    if not isinstance(url, str) or not url or len(url) > MAX_URL or any(ord(c) < 32 for c in url):
        raise ValueError("dirección web vacía, inválida o demasiado larga")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            raise ValueError("solo direcciones http o https")
        if parts.username is not None or parts.password is not None:
            raise ValueError("no se permiten credenciales incrustadas en la URL")
        decoded_url = urllib.parse.unquote(url.strip())
        if private(decoded_url) or EMAIL.search(decoded_url):
            raise ValueError("la URL contiene posibles datos privados")
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        if port not in (80, 443):
            raise ValueError("solo se permiten los puertos web 80 y 443")
        if parts.scheme.lower() == "https" and port != 443 or parts.scheme.lower() == "http" and port != 80:
            raise ValueError("puerto incompatible con el protocolo")
        host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
        if not host or host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            raise ValueError("no se permiten nombres de red local o de pruebas")
        if "%" in host:
            raise ValueError("no se permiten identificadores de zona en la URL")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None and not literal.is_global:
            raise ValueError("no se permiten direcciones IP locales, privadas o reservadas")
        return parts, host, port
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError("nombre de host inválido") from exc


def _public_addresses(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"no se pudo resolver el host público: {exc}") from exc
    addresses: list[str] = []
    for info in infos:
        raw = info[4][0].split("%")[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise ValueError("el DNS devolvió una dirección inválida") from exc
        # Fail closed if any answer is private, loopback, link-local, reserved,
        # multicast, documentation-only or otherwise non-global.
        if not address.is_global:
            raise ValueError("no se permiten destinos locales, privados o reservados")
        if raw not in addresses:
            addresses.append(raw)
    if not addresses:
        raise ValueError("el host no tiene direcciones públicas")
    return addresses


def check_url(url: str) -> None:
    """Validate that an HTTP(S) URL resolves only to globally routable IPs."""
    _, host, port = _url_parts(url)
    _public_addresses(host, port)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, address: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._pinned_address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_address, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str, timeout: float):
        super().__init__(host, port, timeout=timeout)
        self._pinned_address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((self._pinned_address, self.port), self.timeout, self.source_address)
        if self._tunnel_host:
            self._tunnel()
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


def _request(url: str, limit: int, timeout: float) -> tuple[bytes, str, int]:
    """Fetch with pinned public IPs, no proxy inheritance, and bounded redirects/body."""
    current = url
    for redirect in range(MAX_REDIRECTS + 1):
        parts, host, port = _url_parts(current)
        addresses = _public_addresses(host, port)
        target = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))
        last_error: OSError | None = None
        response = None
        connection = None
        for address in addresses:
            try:
                connection_cls = _PinnedHTTPSConnection if parts.scheme.lower() == "https" else _PinnedHTTPConnection
                connection = connection_cls(host, port, address, timeout)
                connection.request("GET", target, headers=AGENT)
                response = connection.getresponse()
                break
            except OSError as exc:
                last_error = exc
                if connection:
                    connection.close()
        if response is None:
            raise ValueError(f"no se pudo conectar al host público: {last_error}")
        try:
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise ValueError("redirección sin destino")
                if redirect >= MAX_REDIRECTS:
                    raise ValueError("demasiadas redirecciones")
                current = urllib.parse.urljoin(current, location)
                continue
            if response.status < 200 or response.status >= 300:
                raise ValueError(f"la página respondió HTTP {response.status}")
            length = response.getheader("Content-Length")
            if length and int(length) > limit:
                raise ValueError("respuesta demasiado grande")
            body = response.read(limit + 1)
            if len(body) > limit:
                raise ValueError("respuesta demasiado grande")
            charset = response.headers.get_content_charset() or "utf-8"
            return body, charset, response.status
        finally:
            connection.close()
    raise ValueError("demasiadas redirecciones")


def fetch(url: str) -> str:
    body, charset, _ = _request(url, LIMIT, 15)
    return body.decode(charset, "replace")


def download(url: str, limit: int = DOWNLOAD_LIMIT) -> bytes:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= DOWNLOAD_LIMIT:
        raise ValueError("límite de descarga inválido")
    body, _, _ = _request(url, limit, 30)
    return body


def redact_text(value: str) -> str:
    """Remove obvious credentials and direct contact details before model use."""
    lines = []
    for line in str(value).splitlines():
        if private(line):
            lines.append("[contenido privado oculto]")
            continue
        line = EMAIL.sub("[correo oculto]", line)
        line = PHONE.sub("[teléfono oculto]", line)
        lines.append(line)
    return "\n".join(lines)


def text_of(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg|template)\b.*?</\1\s*>", " ", page)
    page = re.sub(r"(?is)<!--.*?-->", " ", page)
    text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())
    return redact_text(text)


class _SearchParser(HTMLParser):
    """Parse result links/snippets without relying on HTML attribute ordering."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._title: dict[str, str] | None = None
        self._snippet: dict[str, str] | None = None

    @staticmethod
    def _classes(attrs: dict[str, str]) -> set[str]:
        return set((attrs.get("class") or "").split())

    def handle_starttag(self, tag: str, attrs_list) -> None:
        attrs = dict(attrs_list)
        classes = self._classes(attrs)
        if tag == "a" and "result__a" in classes:
            self._title = {"url": attrs.get("href", ""), "text": ""}
            self.results.append(self._title)
        elif tag in ("a", "div", "td") and "result__snippet" in classes:
            self._snippet = {"text": ""}
            if self.results:
                self.results[-1]["snippet"] = ""

    def handle_data(self, data: str) -> None:
        if self._title is not None:
            self._title["text"] += data
        if self._snippet is not None and self.results:
            self._snippet["text"] += data
            self.results[-1]["snippet"] = self._snippet["text"]

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._title is not None:
            self._title = None
        if tag in ("a", "div", "td") and self._snippet is not None:
            self._snippet = None


def results_of(page: str, count: int = 8) -> str:
    parser = _SearchParser()
    parser.feed(page)
    out: list[str] = []
    seen: set[str] = set()
    for item in parser.results:
        if len(out) >= max(1, min(int(count), 20)):
            break
        href = html.unescape(item.get("url", "")).strip()
        if not href:
            continue
        href = urllib.parse.urljoin("https://duckduckgo.com", href)
        parts = urllib.parse.urlsplit(href)
        if parts.hostname and parts.hostname.endswith("duckduckgo.com"):
            target = urllib.parse.parse_qs(parts.query).get("uddg", [""])[0]
            href = urllib.parse.unquote(target) if target else href
        if href in seen:
            continue
        try:
            _url_parts(href)  # discard credentialed, local, private-IP and unusual-port links
        except ValueError:
            continue
        if href in seen:
            continue
        seen.add(href)
        title = redact_text(" ".join(item.get("text", "").split()))
        snippet = redact_text(" ".join(item.get("snippet", "").split()))
        out.append(f"{title} | {href} | {snippet}")
    return "\n".join(out)


def search(query: str) -> str:
    if not isinstance(query, str) or not query.strip() or len(query) > 400:
        raise ValueError("consulta de búsqueda vacía o demasiado larga")
    page = fetch("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query.strip()}))
    found = results_of(page)
    if not found:
        raise ValueError("sin resultados (o el buscador bloqueó la consulta); usa el navegador")
    return found


def read(url: str) -> str:
    return text_of(fetch(url))[:5000]
