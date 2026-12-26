"""Read-only web research for the desktop agent: search and read a page, standard library only."""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import urllib.parse
import urllib.request

LIMIT = 1_000_000
AGENT = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Freefall"}


def check_url(url: str) -> None:
    """Only public http(s) hosts: a page must not steer the agent into the local network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("solo direcciones http o https")
    for info in socket.getaddrinfo(parts.hostname, None):
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("no leo direcciones locales o privadas")


class _Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str) -> str:
    check_url(url)
    opener = urllib.request.build_opener(_Redirect)
    with opener.open(urllib.request.Request(url, headers=AGENT), timeout=15) as r:
        return r.read(LIMIT).decode(r.headers.get_content_charset() or "utf-8", "replace")


def text_of(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1\s*>", " ", page)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def results_of(page: str, count: int = 8) -> str:
    links = re.findall(r'(?s)class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page)
    snippets = re.findall(r'(?s)class="result__snippet"[^>]*>(.*?)</a>', page)
    out = []
    for i, (href, title) in enumerate(links[:count]):
        href = html.unescape(href)
        target = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query).get("uddg")
        snippet = text_of(snippets[i]) if i < len(snippets) else ""
        out.append(f"{text_of(title)} | {target[0] if target else href} | {snippet}")
    return "\n".join(out)


def search(query: str) -> str:
    found = results_of(fetch("https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})))
    if not found:
        raise ValueError("sin resultados (o el buscador bloqueó la consulta); usa el navegador")
    return found


def read(url: str) -> str:
    return text_of(fetch(url))[:5000]
