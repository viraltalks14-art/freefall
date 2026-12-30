"""Controlled browser for pages and forms, over the DevTools protocol (Edge or Chrome).

No extra dependency. It keeps its own profile, so a sign-in the user does by hand
survives. It never fills passwords or card data, never presses buttons that pay,
delete or publish, and only loads public addresses.
"""

from __future__ import annotations

import atexit
import ipaddress
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
import urllib.parse
from pathlib import Path

from websockets.sync.client import connect

from . import web
from .memory import CREDENTIAL
from .risk import private

CRITICAL = re.compile(
    r"(?i)\b(pay|buy|purchase|checkout|order now|place order|transfer|delete|remove|publish|post|subscribe|"
    r"pagar|pago|comprar|realizar pedido|tramitar|transferir|eliminar|borrar|publicar|suscri\w*|contratar|donar|"
    r"\bsend\b|\bsubmit\b|sign up|register|contactar|enviar|solicitar|crear cuenta|registrar)\b"
)
SENSITIVE = re.compile(r"(?i)password|passwd|contraseñ|cvv|cvc|card|tarjeta|iban|cc-|one-time|\bpin\b|otp")
PERSONAL_FIELD = re.compile(
    r"(?i)e-?mail|correo|phone|mobile|telephone|tel[eé]fono|address|direcci[oó]n|postal|\bzip\b|"
    r"passport|pasaporte|\bdni\b|first.?name|last.?name|full.?name|nombre|apellido"
)
PERSONAL_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
PERSONAL_PHONE = re.compile(r"(?<![\w])(?:\+?\d{1,3}[ .()/-]?)?(?:\d[ .()/-]?){8,12}(?![\w])")
# Values in these fields must never be copied into the model context. Some are
# credentials/payment data; the rest are personal identifiers the page may
# already have filled from its own profile.
REDACT_VALUE = re.compile(
    r"(?i)password|passwd|contraseñ|cvv|cvc|card|tarjeta|iban|cc-|one-time|\bpin\b|otp|"
    r"e-?mail|correo|phone|mobile|telephone|tel[eé]fono|address|direcci[oó]n|postal|c[oó]digo postal|"
    r"\bzip\b|passport|pasaporte|\bdni\b"
)

# Numbers every control and describes it; values of secret fields never leave the page.
SNAPSHOT = """(() => {
 const seen = [...document.querySelectorAll('a[href],button,input,select,textarea,[role=button]')]
   .filter(e => e.type !== 'hidden' && e.getClientRects().length).slice(0, 60);
 const elements = seen.map((e, i) => { e.dataset.ff = i + 1; return {ref: i + 1, tag: e.tagName.toLowerCase(),
   type: e.type || '', name: ((e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label')
     || e.innerText || e.placeholder || e.name || (e.type === 'submit' ? e.value : '') || '').trim().slice(0, 80),
   value: e.type === 'password' ? '[oculto]' : String(e.value || '').slice(0, 60),
   options: e.tagName === 'SELECT' ? [...e.options].slice(0, 20).map(o => o.text) : undefined}; });
 return {url: location.href, title: document.title,
   text: (document.body ? document.body.innerText : '').slice(0, 3000), elements};
})()"""

DESCRIBE = """(ref => { const e = document.querySelector(`[data-ff="${ref}"]`); if (!e) return null;
 const form = e.form || e.closest('form');
 return {tag: e.tagName, type: e.type || '',
  hints: [e.type, e.name, e.id, e.autocomplete, e.getAttribute('aria-label'), e.placeholder,
    e.labels && e.labels[0] && e.labels[0].innerText].join(' '),
  label: [e.innerText, e.value, e.getAttribute('aria-label'), e.title, e.name].join(' '),
  formFields: form ? [...form.querySelectorAll('input,select,textarea')].map(f =>
    [f.type, f.name, f.id, f.autocomplete, f.getAttribute('aria-label'), f.placeholder,
     f.labels && [...f.labels].map(l => l.innerText).join(' ')].join(' ')) : [],
  formText: form ? [form.action, form.id, form.getAttribute('name')].join(' ') : ''}; })"""


def find_browser() -> str | None:
    if os.environ.get("FREEFALL_BROWSER"):
        return os.environ["FREEFALL_BROWSER"]
    for base in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        for tail in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            if os.environ.get(base) and Path(os.environ[base], tail).is_file():
                return str(Path(os.environ[base], tail))
    return shutil.which("msedge") or shutil.which("chromium") or shutil.which("google-chrome")


class Browser:
    def __init__(
        self, profile: Path | None = None, check=web.check_url, headless: bool = False, extra: tuple[str, ...] = ()
    ):
        self.profile = Path(profile or Path.home() / "Freefall Projects" / ".freefall-browser")
        self.check, self.headless, self.extra = check, headless, extra
        self.proc = self.ws = None
        self.number = 0
        atexit.register(self.close)  # a left-over window would keep the profile locked

    @staticmethod
    def _validate_devtools_url(value: object, port: int) -> str:
        """Only connect to the loopback DevTools endpoint of our own browser port."""
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError("dirección DevTools inválida")
        try:
            parsed = urllib.parse.urlsplit(value)
            host = (parsed.hostname or "").lower()
            address = ipaddress.ip_address(host) if host and host != "localhost" else None
            loopback = host == "localhost" or (address is not None and address.is_loopback)
            if (
                parsed.scheme != "ws"
                or not loopback
                or parsed.port != port
                or parsed.username is not None
                or parsed.password is not None
                or not parsed.path.startswith("/devtools/page/")
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("DevTools no pertenece al navegador local")
        except ValueError as exc:
            raise ValueError("dirección DevTools no confiable") from exc
        return value

    def start(self) -> None:
        if self.proc and self.proc.poll() is None and self.ws:
            return
        self.close()
        exe = find_browser()
        if not exe:
            raise ValueError("no encuentro Edge ni Chrome")
        if self.profile.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(self.profile):
            raise ValueError("el perfil del navegador no puede ser un enlace")
        self.profile.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(self.profile, 0o700)
        port_file = self.profile / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        args = [
            exe,
            "--remote-debugging-port=0",
            f"--user-data-dir={self.profile}",
            "--no-first-run",
            "--no-default-browser-check",
            *(["--headless=new"] if self.headless else []),
            *self.extra,
            "about:blank",
        ]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        end = time.monotonic() + 30
        while time.monotonic() < end:
            try:
                port = int(port_file.read_text().split()[0])
                if port < 1 or port > 65535 or port_file.is_symlink():
                    raise ValueError("puerto DevTools inválido")
                with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=5) as r:
                    page = next(t for t in json.load(r) if t["type"] == "page")
                endpoint = self._validate_devtools_url(page.get("webSocketDebuggerUrl"), port)
                self.ws = connect(endpoint, max_size=None, proxy=None)
                break
            except (OSError, ValueError, IndexError, StopIteration, KeyError, TypeError):
                time.sleep(0.2)
        else:
            self.close()
            raise ValueError("el navegador no arrancó")
        self.call("Page.setDownloadBehavior", behavior="deny")

    def close(self) -> None:
        if self.ws:
            try:
                self.ws.close()
            except OSError:
                pass
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = self.ws = None

    def _send(self, method: str, params: dict) -> int:
        self.number += 1
        self.ws.send(json.dumps({"id": self.number, "method": method, "params": params}))
        return self.number

    def _event(self, message: dict) -> None:
        if message.get("method") != "Fetch.requestPaused":
            return
        request, url = message["params"]["requestId"], message["params"]["request"]["url"]
        try:
            if not url.startswith(("data:", "blob:", "about:")):
                self.check(url)
            self._send("Fetch.continueRequest", {"requestId": request})
        except (ValueError, OSError):
            self._send("Fetch.failRequest", {"requestId": request, "errorReason": "BlockedByClient"})

    def _pump(self, seconds: float, wanted: int = 0) -> dict | None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                message = json.loads(self.ws.recv(timeout=left))
            except TimeoutError:
                break
            if wanted and message.get("id") == wanted:
                return message
            self._event(message)
        return None

    def call(self, method: str, **params) -> dict:
        reply = self._pump(30, self._send(method, params))
        if reply is None:
            raise ValueError(f"el navegador no respondió a {method}")
        if "error" in reply:
            raise ValueError(f"{method}: {reply['error'].get('message')}")
        return reply.get("result", {})

    def evaluate(self, script: str):
        result = self.call("Runtime.evaluate", expression=script, returnByValue=True)
        if "exceptionDetails" in result:
            raise ValueError("la página rechazó la operación")
        return result["result"].get("value")

    def settle(self) -> None:
        self._pump(0.5)
        for _ in range(40):
            try:
                if self.evaluate("document.readyState") == "complete":
                    return
            except ValueError:
                pass  # navigating: the old page is gone
            self._pump(0.25)

    @staticmethod
    def _redact_text(value: str) -> str:
        """Remove credentials and common personal identifiers before model context."""
        lines = []
        for line in str(value).split("\n"):
            if private(line) or CREDENTIAL.search(line):
                lines.append("[oculto: posible dato privado]")
                continue
            line = PERSONAL_EMAIL.sub("[correo oculto]", line)
            line = PERSONAL_PHONE.sub("[teléfono oculto]", line)
            lines.append(line)
        return "\n".join(lines)

    def snapshot(self) -> dict:
        page = self.evaluate(SNAPSHOT)
        if not isinstance(page, dict):
            raise ValueError("el navegador devolvió una captura inválida")
        # Do not let identifiers escape through metadata, links or select options.
        page["url"] = self._redact_text(page.get("url", ""))
        page["title"] = self._redact_text(page.get("title", ""))
        page["text"] = self._redact_text(page.get("text", ""))
        for element in page.get("elements", []):
            value = str(element.get("value") or "")
            name = self._redact_text(element.get("name", ""))
            element["name"] = name
            hints = f"{name} {element.get('type', '')}"
            if (
                REDACT_VALUE.search(hints)
                or private(value)
                or CREDENTIAL.search(value)
                or PERSONAL_EMAIL.search(value)
                or PERSONAL_PHONE.search(value)
            ):
                element["value"] = "[oculto]" if value else ""
            options = element.get("options")
            if isinstance(options, list):
                element["options"] = [self._redact_text(option) for option in options[:20]]
        return page

    def _element(self, ref) -> dict:
        # Providers often serialise a numeric ref as a string; accept the
        # unambiguous form instead of failing a valid element reference.
        if isinstance(ref, str) and ref.strip().isdigit():
            ref = int(ref.strip())
        if isinstance(ref, bool) or not isinstance(ref, (int, float)) or int(ref) != ref or not 1 <= int(ref) <= 60:
            raise ValueError("referencia de elemento inválida; usa op=snapshot")
        info = self.evaluate(f"{DESCRIBE}({int(ref)})")
        if not info:
            raise ValueError(f"no existe el elemento {ref}; usa op=snapshot")
        form_fields = info.pop("formFields", [])
        info["secretForm"] = any(
            SENSITIVE.search(str(hint)) or PERSONAL_FIELD.search(str(hint)) for hint in form_fields
        )
        return info

    def act(self, op: str, url: str = "", ref: int = 0, value: str = "") -> dict:
        """Returns the page after the operation. Raises ValueError when refused."""
        if op == "close":
            self.close()
            return {}
        self.start()
        self.call("Fetch.enable", patterns=[{"urlPattern": "*"}])
        try:
            return self._act(op, url, ref, value)
        finally:  # nobody answers paused requests between actions, and the user may be signing in
            self.call("Fetch.disable")

    def _act(self, op: str, url: str, ref: int, value: str) -> dict:
        if op == "goto":
            self.check(url)
            error = self.call("Page.navigate", url=url).get("errorText")
            if error:
                raise ValueError(f"no se pudo abrir la página: {error}")
        elif op in ("fill", "select", "click"):
            info = self._element(ref)
            target = f"""document.querySelector('[data-ff="{int(ref)}"]')"""
            if op == "click":
                submits = info["type"] in ("submit", "image")
                if CRITICAL.search(info["label"]) or (
                    submits and (info["secretForm"] or CRITICAL.search(info["formText"]))
                ):
                    raise ValueError(
                        "BLOQUEADO: ese botón realiza una operación crítica o envía datos personales; lo pulsa el usuario"
                    )
                self.evaluate(f"{target}.click()")
            else:
                if info["type"] in ("password", "file") or SENSITIVE.search(info["hints"]):
                    raise ValueError("BLOQUEADO: no relleno contraseñas, tarjetas ni archivos")
                if private(value) or CREDENTIAL.search(value):
                    raise ValueError("BLOQUEADO: dato privado")
                changed = self.evaluate(f"""((e, v) => {{
                    if (e.tagName === 'SELECT') {{ const o = [...e.options].find(o => o.text === v || o.value === v);
                      if (!o) return false; v = o.value; }}
                    else if (e.type === 'checkbox' || e.type === 'radio') return false;
                    const proto = e.tagName === 'SELECT' ? HTMLSelectElement.prototype
                      : e.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                    if (!setter) return false;
                    e.focus(); setter.call(e, v);
                    e.dispatchEvent(new Event('input', {{bubbles: true}}));
                    e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})({target}, {json.dumps(value)})""")
                if not changed:
                    raise ValueError("ese valor no se puede poner (casillas: usa click)")
        elif op != "snapshot":
            raise ValueError("op debe ser goto, snapshot, fill, select, click o close")
        self.settle()
        page = self.snapshot()
        if page["url"].startswith("http"):
            self.check(page["url"])  # it may have moved on its own since the last action
        return page
