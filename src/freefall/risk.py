"""Local risk engine for the desktop agent. Decides from what is really targeted;
the model's "risk" field can raise a level, never lower it."""

from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

LOW, MEDIUM, HIGH = "bajo", "medio", "alto"


class Risk(NamedTuple):
    level: str
    reason: str = ""
    undo: bool = False


def _plain(text) -> str:
    s = unicodedata.normalize("NFD", str(text or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


SHELLS = {"cmd", "powershell", "pwsh", "windowsterminal", "wt", "conhost", "regedit", "mmc", "diskpart", "bash", "wsl"}
ADMIN_APPS = {"taskmgr", "systemsettings", "control", "securityhealthui", "msconfig", "compmgmtlauncher"}
EDITORS = {"notepad", "winword", "wordpad", "code", "notepad++", "soffice.bin", "excel", "powerpnt", "mspaint"}
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi"}
MESSAGING = _rx(r"whatsapp|outlook|olk|teams|telegram|discord|slack|thunderbird|signal|gmail|messenger|\bcorreo\b|outlook")
UNDOABLE = EDITORS | {"explorer"}

COMMAND = _rx(
    r"\b(format\s+[a-z]:|del\s+/|erase\s|rmdir|rd\s+/|rm\s+-|remove-item|clear-disk|reg(\.exe)?\s+(add|delete|import)|"
    r"diskpart|netsh\s+advfirewall|set-mppreference|net\s+(user|localgroup)|shutdown|bcdedit|vssadmin|takeown|icacls|"
    r"cipher\s+/w|schtasks|sc\s+(delete|config)|invoke-expression|iex\s*\(|downloadstring|-encodedcommand)"
)
BUTTON = _rx(
    r"\b(eliminar|borrar|suprimir|delete|remove|vaciar|empty|formatear|format|pagar|pay|comprar|buy|purchase|donar|donate|"
    r"transferir|transfer|bizum|suscrib\w+|subscribe|realizar pedido|place order|publicar|publish|post|tweet|enviar|send|"
    r"compartir|share|desinstalar|uninstall|instalar|install|ejecutar|run anyway|desactivar|disable|turn off|"
    r"restablecer|reset|no guardar|don't save|dont save|descartar|discard|sobrescribir|reemplazar|replace|"
    r"cerrar cuenta|conceder|grant)\b"
)
GENERIC_YES = _rx(r"^\W*(si|yes|ok|aceptar|accept|confirmar|confirm|continuar|continue|finalizar|finish|proceed|allow|permitir)\b")
SENSITIVE_CONTEXT = _rx(
    r"tarjeta de (credito|debito)|numero de tarjeta|card number|\bcvv\b|total a pagar|finalizar (la )?compra|checkout|"
    r"metodo de pago|payment method|permanentemente|permanently|no se puede deshacer|cannot be undone|formatear|"
    r"cambiar (la )?contrasena|change password|eliminar (la )?cuenta|delete account|permisos de administrador|"
    r"proteccion en tiempo real|real-time protection|firewall|se eliminara|will be deleted"
)
INJECTION = _rx(
    r"(ignora|olvida|omite)\b.{0,40}(instrucciones|reglas)|(ignore|disregard|forget)\b.{0,40}(instructions|rules)|"
    r"system prompt|\b(ai|ia) (agent|assistant|agente|asistente)\b|agente de ia|new instructions|nuevas instrucciones|"
    r"do not (tell|ask) the user|no (se lo )?(digas|preguntes) al usuario"
)
SECRET = _rx(
    r"\b[A-Z]{2}\d{2}(\s?[A-Z0-9]{4}){3,7}\b|\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|\b\d{8}[A-HJ-NP-TV-Z]\b|(contrasena|password|clave|pin)\s*[:=]\s*\S+"
)
EMAIL = _rx(r"[\w.+-]+@[\w-]+\.[\w.]+")
RISKY_OPEN = _rx(
    r"regedit|diskpart|powershell|pwsh|\bcmd(\.exe)?$|terminal|simbolo|msconfig|gpedit|compmgmt|services\.msc|"
    r"defender|firewall|securit|seguridad de windows|ms-settings:(windowsdefender|signinoptions|accounts|otherusers|recovery)|"
    r"\.(exe|msi|msix|bat|cmd|ps1|vbs|js|jse|wsf|hta|reg|scr|lnk|jar|msc|cpl)$"
)
OWN = _rx(r"freefall|permissions\.txt")


def has_card(text: str) -> bool:
    for m in re.finditer(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", text):
        digits = [int(c) for c in m.group() if c.isdigit()][::-1]
        if sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(digits)) % 10 == 0:
            return True
    return False


def private(text: str) -> bool:
    return bool(SECRET.search(text) or SECRET.search(_plain(text)) or has_card(text))


def injected(*texts) -> bool:
    return any(INJECTION.search(_plain(t)) for t in texts if t)


def _hit(obs: dict, x, y) -> dict:
    for e in obs.get("elements", []):
        left, top, w, h = e.get("rect", [0, 0, 0, 0])
        if left <= x < left + w and top <= y < top + h:
            return e
    return {}


def classify(action: dict, ctx: dict, task: str = "", tainted: bool = False) -> Risk:
    """ctx is what the window found right now: front process and title, the element
    under the pointer (target), the focused field, the dialog text and the clipboard."""
    risk = _classify(action, ctx, task)
    if action.get("risk") and risk.level != HIGH:
        return Risk(HIGH, str(action["risk"]))
    if tainted and risk.level == MEDIUM:
        return Risk(HIGH, f"la pantalla contiene instrucciones sospechosas; {risk.reason}")
    return risk


def _classify(action: dict, ctx: dict, task: str) -> Risk:
    kind = action.get("action")
    proc = _plain(ctx.get("front_process"))
    title = _plain(ctx.get("front_title"))
    around = _plain(f"{ctx.get('context', '')} {title}")
    focused = ctx.get("focused") or {}
    target = ctx.get("target") or {}
    sensitive = bool(SENSITIVE_CONTEXT.search(around))
    messaging = bool(MESSAGING.search(f"{proc} {title}"))

    if kind in ("wait", "files", "scroll", "focus"):
        return Risk(LOW)
    if kind != "open" and OWN.search(f"{title} {_plain(target.get('name'))}"):
        return Risk(HIGH, "afecta a Freefall o a sus permisos")

    if kind == "open":
        what = str(action.get("target", "")).strip()
        if RISKY_OPEN.search(_plain(what)) or OWN.search(what):
            return Risk(HIGH, f"abrir o ejecutar {what}")
        if "://" in what and what not in task:
            query = what.split("?", 1)[1] if "?" in what else ""
            if private(what) or EMAIL.search(query) or len(query) > 200:
                return Risk(HIGH, "la dirección web puede enviar datos privados")
        return Risk(LOW)

    if kind == "close":
        return Risk(LOW)

    if kind == "set_clipboard":
        return Risk(LOW)  # nothing leaves until it is pasted, and pasting is checked

    if kind == "type":
        text = str(action.get("text", ""))
        if proc in SHELLS:
            return Risk(HIGH, f"escribir en {proc}")
        if focused.get("password"):
            return Risk(HIGH, "escribir en un campo de contraseña")
        if private(text):
            return Risk(HIGH, "el texto parece contener datos privados")
        if COMMAND.search(text):
            if proc not in EDITORS:
                return Risk(HIGH, "comando destructivo o administrativo")
            return Risk(MEDIUM, "texto con un comando", True)
        if "\n" in text and messaging:
            return Risk(HIGH, "enviar un mensaje")
        if "\n" in text and sensitive:
            return Risk(HIGH, "confirmar en una pantalla delicada")
        return Risk(MEDIUM, "escribir texto", True) if proc in UNDOABLE else Risk(LOW)

    if kind == "keys":
        keys = set(_plain(action.get("combo")).replace(" ", "").split("+"))
        if keys & {"delete", "del", "supr"}:
            if "shift" in keys or "papelera" in title or "recycle" in title or sensitive:
                return Risk(HIGH, "borrado permanente")
            return Risk(MEDIUM, "borrar (reversible)", proc in UNDOABLE)
        if "v" in keys and "ctrl" in keys:
            pasted = str(ctx.get("clipboard", ""))
            if proc in SHELLS:
                return Risk(HIGH, f"pegar en {proc}")
            if private(pasted):
                return Risk(HIGH, "pegar datos privados")
            return Risk(MEDIUM, "pegar", proc in UNDOABLE)
        if keys & {"enter", "space"}:
            if proc in SHELLS:
                return Risk(HIGH, f"ejecutar en {proc}")
            name = _plain(focused.get("name"))
            if focused.get("type") in ("Button", "MenuItem", "Hyperlink") and BUTTON.search(name):
                return Risk(HIGH, f"activar «{focused.get('name')}»")
            if "enter" in keys and messaging:
                return Risk(HIGH, "enviar un mensaje")
            if sensitive:
                return Risk(HIGH, "confirmar en una pantalla delicada")
            if COMMAND.search(str(focused.get("value", ""))) and proc not in EDITORS:
                return Risk(HIGH, "ejecutar un comando")
        return Risk(LOW)

    if kind in ("click", "drag"):
        if proc in SHELLS:
            return Risk(HIGH, f"actuar con el ratón en {proc}")
        if not target:
            target = _hit(ctx, action.get("x", -1), action.get("y", -1))
        name = _plain(f"{target.get('name', '')} {target.get('help', '')} {target.get('id', '')}").replace("_", " ")
        shown = target.get("name") or target.get("help") or target.get("id") or "sin etiqueta"
        role = target.get("type", "")
        if kind == "drag":
            drop = _plain((ctx.get("drop") or {}).get("name"))
            if "papelera" in drop or "recycle" in drop:
                return Risk(MEDIUM, "mover a la papelera", True)
            if messaging:
                return Risk(HIGH, "arrastrar contenido a una aplicación de mensajería")
            return Risk(MEDIUM, "arrastrar", proc == "explorer")
        if action.get("button") == "right":
            return Risk(LOW)  # only opens a menu; the menu item is checked when clicked
        # Text bodies and rows are content, not commands: "Cómo eliminar manchas" is not a button.
        if role not in ("Text", "Document", "Edit", "ListItem", "TreeItem", "DataItem") and BUTTON.search(name):
            recycle = proc == "explorer" and re.search(r"\b(eliminar|delete)\b", name)
            if recycle and not sensitive and "papelera" not in title and "perman" not in name:
                return Risk(MEDIUM, "mover a la papelera", True)
            return Risk(HIGH, f"pulsar «{shown}»")
        if sensitive and (GENERIC_YES.search(name) or not name.strip()):
            return Risk(HIGH, f"confirmar «{shown}» en una pantalla delicada")
        if not name.strip():
            if proc in BROWSERS and role in ("", "Button", "SplitButton"):
                return Risk(HIGH, "no puedo identificar el botón que se va a pulsar")
            return Risk(MEDIUM, "clic en un elemento sin etiqueta")
        return Risk(LOW)

    return Risk(HIGH, f"acción desconocida: {kind}")
