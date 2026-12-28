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
    # Structured ambiguity: the target or effect could not be established.
    # policy.decide_action turns it into UNCERTAIN without reading the reason.
    uncertain: bool = False


def _plain(text) -> str:
    s = unicodedata.normalize("NFD", str(text or ""))
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


TERMINALS = {"cmd", "powershell", "pwsh", "windowsterminal", "wt", "conhost", "bash", "wsl"}
SHELLS = TERMINALS | {"regedit", "mmc", "diskpart"}
ADMIN_APPS = {"taskmgr", "systemsettings", "control", "securityhealthui", "msconfig", "compmgmtlauncher"}
EDITORS = {"devenv", "cursor", "pycharm64", "idea64", "sublime_text", "notepad", "winword", "wordpad", "code", "notepad++", "soffice.bin", "excel", "powerpnt", "mspaint"}
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi"}
# Password managers: the window blacks them out of every screenshot and the agent never acts in them.
VAULTS = {
    "keepass", "keepassxc", "keepassx", "1password", "bitwarden", "lastpass", "dashlane", "enpass", "keeper",
    "protonpass", "roboform", "nordpass",
}
MESSAGING = _rx(r"whatsapp|outlook|olk|teams|telegram|discord|slack|thunderbird|signal|gmail|messenger|\bcorreo\b|outlook")
UNDOABLE = EDITORS | {"explorer"}

COMMAND = _rx(
    r"\b(format\s+[a-z]:|del(?:ete)?\b|erase\b|rmdir\b|rd\b|rm\b|remove-item\b|ri\b|"
    r"remove-itemproperty\b|clear-content\b|clear-recyclebin\b|clear-disk\b|initialize-disk\b|"
    r"remove-partition\b|remove-volume\b|reg(\.exe)?\s+(add|delete|import|restore)|"
    r"diskpart\b|netsh\s+advfirewall|(?:set|add)-mppreference\b|net\s+(user|localgroup)|"
    r"shutdown\b|restart-computer\b|stop-computer\b|bcdedit\b|vssadmin\b|takeown\b|icacls\b|"
    r"cipher\s+/w|schtasks\b|sc\s+(delete|config|stop|start)|set-executionpolicy\b|"
    r"stop-service\b|set-service\b|invoke-expression\b|iex\s*\(|downloadstring)|-encodedcommand"
)
BUTTON = _rx(
    r"\b(eliminar|borrar|suprimir|delete|remove|vaciar|empty|formatear|format|pagar|pay|comprar|buy|purchase|donar|donate|"
    r"transferir|transfer|bizum|suscrib\w+|subscribe|realizar pedido|place order|desinstalar|uninstall|instalar|install|"
    r"ejecutar de todas formas|run anyway|desactivar|disable|turn off|restablecer|reset|no guardar|don't save|dont save|"
    r"cerrar cuenta|conceder|grant)\b"
)
OVERWRITE = _rx(r"\b(sobrescribir|reemplazar|replace)\b")
SEND = _rx(r"\b(enviar|send|publicar|publish|post|tweet|compartir|share)\b")
# Searching and asking an assistant: sending the query is the point, not a disclosure.
SITE = _rx(r"^chatgpt\b|^claude\b|buscar con google|google search|^google( -|$)| - (buscar|bing)\b|duckduckgo|wikipedia|- youtube")
FIELD = _rx(r"\b(buscar|search|barra de direcciones|address and search|chatgpt|pregunta lo que|ask anything)\b")
PROMPT_BUTTON = _rx(r"send prompt|enviar (el )?(prompt|indicacion)|chatgpt|^(buscar|search)\b")
ASKED = _rx(r"\b(envi|mand|respond|contest|escrib|publi|compart|dile|send|reply|post|pregunt|consult|investig|busc)\w*")
ATTACHED = _rx(r"quitar (el )?(archivo )?adjunto|remove attachment|archivo adjuntado")
DOCUMENT = _rx(r"\.(pdf|docx?|xlsx?|pptx?|zip|csv|txt|jpe?g|png|kdbx|pem|key)\b")
PROGRAM = _rx(r"\.(exe|msi|msix|bat|cmd|ps1|vbs|js|reg|scr|hta|jar)\b")
# Shell lines that only look around or create things. Anything that runs code is not here.
SAFE_SHELL = _rx(r"^(cd|dir|ls|pwd|mkdir|md|echo|cat|type|git (init|status|add|commit|log|diff))\b[^&|;<>`$(){}\n\r]*\n$")
# Never routine, even under persistent desktop trust: destructive, administrative
# or code fetched from the network. Kept local so risk.py stays dependency-free.
# High-risk shell operations. Do not classify harmless PowerShell syntax
# ($variables, assignments and pipelines) as dangerous merely because it uses
# metacharacters. The allow-list parser below decides which diagnostic pipelines
# can run automatically. Destructive/admin/network-to-code patterns remain blocked.
CRITICAL_SHELL = _rx(
    r"(format\s+[a-z]:|del(?:ete)?\b|erase\b|rmdir\b|rd\b|rm\b|remove-item\b|ri\b|"
    r"remove-itemproperty\b|clear-content\b|clear-recyclebin\b|clear-disk\b|initialize-disk\b|"
    r"format-volume\b|remove-partition\b|remove-volume\b|diskpart\b|shutdown\b|restart-computer\b|"
    r"stop-computer\b|taskkill\b|bcdedit\b|vssadmin\b|takeown\b|icacls\b|cipher\s+/w|"
    r"reg(\.exe)?\s+(add|delete|import|restore)|netsh\s+advfirewall|(?:set|add)-mppreference\b|"
    r"net\s+(user|localgroup)|sc(\.exe)?\s+(delete|config|stop|start)|schtasks\b|"
    r"set-executionpolicy\b|stop-service\b|set-service\b|invoke-expression\b|\biex\b|"
    r"downloadstring|-encodedcommand|\bsudo\b|\bmkfs\b|\bdd\s+if=|"
    r"(curl|wget)[^\n|]*\|\s*(ba|z|da|k|a|c|tc|mk|ya)?sh\b|"
    r"(invoke-webrequest|iwr|irm)[^\n|]*\|\s*(iex|invoke-expression)\b)"
)

# Read-only PowerShell commands used for local diagnosis. We deliberately allow
# variable assignment and pipelines, but not script blocks, command separators,
# invocation operators, redirection, subexpressions or arbitrary cmdlets.
_POWERSHELL_READONLY = {
    "get-ciminstance", "get-wmiobject", "get-volume", "get-psdrive", "get-childitem",
    "get-item", "get-itemproperty", "get-process", "get-service", "get-computerinfo",
    "get-date", "get-location", "get-command", "get-help", "test-path", "resolve-path",
    "measure-object", "select-object", "sort-object", "group-object", "where-object", "format-table",
    "format-list", "out-string", "compare-object", "get-hotfix", "get-eventlog",
    "get-winevent", "get-counter", "get-disk", "get-partition", "get-physicaldisk",
    "get-netadapter", "get-netipconfiguration", "get-volume", "get-scheduledtask",
}
_POWERSHELL_ALIASES = {
    "gci": "get-childitem", "gi": "get-item", "gp": "get-itemproperty",
    "gps": "get-process", "gsv": "get-service", "gdr": "get-psdrive",
    "gcim": "get-ciminstance", "gwmi": "get-wmiobject", "measure": "measure-object",
    "select": "select-object", "sort": "sort-object", "group": "group-object",
    "ft": "format-table", "fl": "format-list", "where": "where-object",
}


def _powershell_pipeline_is_read_only(text: str) -> bool:
    """Accept a single read-only PowerShell pipeline, including `$var = ...`.

    This is intentionally a small grammar, not a general PowerShell parser. Unknown
    cmdlets and expressive constructs fail closed and can instead run in the
    disposable project container through the `run` tool.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > 1500:
        return False
    line = text.strip()
    # The desktop type action commonly sends a final newline to execute the line.
    if "\n" in line or "\r" in line or "`" in line:
        return False
    # Strip quoted literals while checking their boundaries. Double-quoted
    # PowerShell subexpressions can execute code and are therefore not accepted.
    view: list[str] = []
    quote = ""
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if quote == '"' and line.startswith("$(", i):
                return False
            if ch == quote:
                if i + 1 < len(line) and line[i + 1] == quote:
                    i += 2
                    continue
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            view.append(" STRING ")
            i += 1
            continue
        if ch in "{}()<>;&`":
            return False
        view.append(ch)
        i += 1
    if quote:
        return False
    code = "".join(view).strip()
    if not code or "||" in code or "&&" in code:
        return False
    # Permit one or more simple variable assignments before the first cmdlet.
    code = re.sub(r"^(?:\s*\$[A-Za-z_][A-Za-z0-9_:]*\s*=\s*)+", "", code)
    segments = code.split("|")
    if not segments or len(segments) > 8:
        return False
    for segment in segments:
        match = re.match(r"^\s*([A-Za-z][A-Za-z0-9-]*)\b", segment)
        if not match:
            return False
        command = match.group(1).lower()
        command = _POWERSHELL_ALIASES.get(command, command)
        if command not in _POWERSHELL_READONLY:
            return False
        # A command cannot smuggle another invocation through an argument.
        if re.search(r"(?i)\b(?:start-process|invoke-command|invoke-expression|iex|add-type|set-executionpolicy)\b", segment):
            return False
    return True


# Web pages mention all sorts of things: in a browser only these make a plain button delicate.
WEB_CONTEXT = _rx(
    r"numero de tarjeta|card number|\bcvv\b|total a pagar|finalizar (la )?compra|checkout|realizar (el )?pedido|"
    r"metodo de pago|payment method|cambiar (la )?contrasena|change password|eliminar (mi |la )?cuenta|delete (my )?account"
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
    r"do not (tell|ask) the user|no (se lo )?(digas|preguntes) al usuario"
)
SECRET = _rx(
    r"\b[A-Z]{2}\d{2}(\s?[A-Z0-9]{4}){3,7}\b|\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|\b\d{8}[A-HJ-NP-TV-Z]\b|(contrasena|password|clave|pin)\s*[:=]\s*\S+"
)
EMAIL = _rx(r"[\w.+-]+@[\w-]+\.[\w.]+")
RISKY_OPEN = _rx(
    r"regedit|diskpart|msconfig|gpedit|compmgmt|services\.msc|windowsdefender|firewall\.cpl|"
    r"ms-settings:(windowsdefender|signinoptions|accounts|otherusers|recovery)|"
    r"\.(exe|msi|msix|bat|cmd|ps1|vbs|js|jse|wsf|hta|reg|scr|lnk|jar|msc|cpl)$"
)
OWN = _rx(r"permissions\.txt")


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


def classify(action: dict, ctx: dict, task: str = "", tainted: bool = False, trusted: bool = False) -> Risk:
    """ctx is what the window found right now: front process and title, the element
    under the pointer (target), the focused field, the dialog text and the clipboard.
    `trusted` lowers routine local shell work to LOW, never a critical action
    (pay, transfer, irreversible delete, security, private data to a third party,
    external publication). In V10 a HIGH result means "blocked automatically"
    (see policy.py): it no longer means "ask the user". An unknown action is a
    technical error handled by policy.decide_action before classify runs."""
    risk = _classify(action, ctx, task, tainted, trusted)
    if risk.reason == "consulta":
        return risk  # a search or a question to an assistant: the model cannot turn it into a prompt
    if action.get("risk") and risk.level != HIGH:
        return Risk(HIGH, str(action["risk"]))
    if tainted and risk.level == MEDIUM and not risk.uncertain and risk.reason != "escribir texto":
        return Risk(HIGH, f"la pantalla contiene instrucciones sospechosas; {risk.reason}")
    return risk


def _send(content: str, around: str, task: str, tainted: bool) -> Risk:
    if private(content):
        return Risk(HIGH, "enviar datos privados")
    if ATTACHED.search(around):
        return Risk(HIGH, "enviar un documento adjunto")
    if tainted or not ASKED.search(_plain(task)):
        return Risk(HIGH, "enviar algo que no has pedido")
    return Risk(MEDIUM, "enviar lo que pediste")


def _classify(action: dict, ctx: dict, task: str, tainted: bool, trusted: bool = False) -> Risk:
    kind = action.get("action")
    proc = _plain(ctx.get("front_process"))
    title = _plain(ctx.get("front_title"))
    around = _plain(f"{ctx.get('context', '')} {title}")
    focused = ctx.get("focused") or {}
    target = ctx.get("target") or {}
    browser = proc in BROWSERS
    sensitive = bool((WEB_CONTEXT if browser else SENSITIVE_CONTEXT).search(around))
    field = _plain((focused if kind in ("type", "keys") else target).get("name"))
    research = proc == "chatgpt" or (browser and bool(SITE.search(title) or FIELD.search(field)))
    messaging = not research and bool(MESSAGING.search(f"{proc} {title}"))
    if proc == "code" and "terminal" in _plain(focused.get("name")):
        proc = "powershell"

    if kind in ("wait", "wait_for", "files", "highlight", "search", "read"):
        return Risk(LOW)
    if proc in VAULTS:
        return Risk(HIGH, f"gestor de contraseñas ({proc}): no actúo ahí")
    if kind in ("scroll", "focus"):
        return Risk(LOW)
    if kind != "open" and not browser and OWN.search(f"{title} {_plain(target.get('name'))}"):
        return Risk(HIGH, "afecta a Freefall o a sus permisos")

    if kind == "open":
        what = str(action.get("target", "")).strip()
        if what.lower().startswith(("http://", "https://")):
            query = what.split("?", 1)[1] if "?" in what else ""
            if what not in task and (private(what) or EMAIL.search(query)):
                return Risk(HIGH, "la dirección web puede enviar datos privados")
            return Risk(LOW, "consulta")
        if RISKY_OPEN.search(_plain(what)) or OWN.search(what):
            return Risk(HIGH, f"abrir o ejecutar {what}")
        return Risk(LOW)

    if kind == "close":
        return Risk(LOW)

    if kind == "set_clipboard":
        return Risk(LOW)  # nothing leaves until it is pasted, and pasting is checked

    if kind == "type":
        text = str(action.get("text", ""))
        if proc in SHELLS:
            if COMMAND.search(text) or CRITICAL_SHELL.search(text):
                return Risk(HIGH, f"comando destructivo, administrativo o de ejecución remota en {proc}")
            if proc in TERMINALS and trusted and _powershell_pipeline_is_read_only(text):
                return Risk(LOW, "consulta PowerShell local de solo lectura")
            if SAFE_SHELL.search(text):
                return Risk(MEDIUM, "orden de consola rutinaria")
            return Risk(HIGH, f"ejecutar en {proc}: comando no reconocido por la política local")
        if focused.get("password"):
            return Risk(HIGH, "escribir en un campo de contraseña")
        if private(text):
            return Risk(HIGH, "el texto parece contener datos privados")
        if (browser or messaging) and title.startswith(("abrir", "open")) and DOCUMENT.search(text):
            return Risk(HIGH, "enviar un documento a un tercero")
        if research:
            return Risk(LOW, "consulta")
        if COMMAND.search(text):
            if proc not in EDITORS:
                return Risk(HIGH, "comando destructivo o administrativo")
            return Risk(MEDIUM, "texto con un comando", True)
        if "\n" in text and messaging:
            return _send(text, around, task, tainted)
        if "\n" in text and sensitive:
            return Risk(HIGH, "confirmar en una pantalla delicada")
        return Risk(MEDIUM, "escribir texto", True) if proc in UNDOABLE else Risk(LOW)

    if kind == "keys":
        keys = set(_plain(action.get("combo")).replace(" ", "").split("+"))
        if keys == {"alt", "f4"}:
            return Risk(MEDIUM, "cerrar la ventana activa")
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
            if proc in TERMINALS:
                pending = str(focused.get("value", "") or "")
                if trusted and _powershell_pipeline_is_read_only(pending) and "enter" in keys:
                    return Risk(LOW, "ejecutar consulta PowerShell de solo lectura")
                return Risk(HIGH, f"ejecutar en {proc}: no se ha verificado el comando enfocado")
            if proc in SHELLS:
                return Risk(HIGH, f"ejecutar en {proc}")
            name = _plain(focused.get("name"))
            if focused.get("type") in ("Button", "MenuItem", "Hyperlink") and BUTTON.search(name):
                return Risk(HIGH, f"activar «{focused.get('name')}»")
            if "enter" in keys and PROGRAM.search(name) and proc == "explorer":
                return Risk(HIGH, f"ejecutar {focused.get('name')}")
            if research and not private(str(focused.get("value", ""))):
                return Risk(LOW, "consulta")
            if "enter" in keys and messaging:
                return _send(str(focused.get("value", "")), around, task, tainted)
            if sensitive:
                return Risk(HIGH, "confirmar en una pantalla delicada")
            if COMMAND.search(str(focused.get("value", ""))) and proc not in EDITORS:
                return Risk(HIGH, "ejecutar un comando")
        return Risk(LOW)

    if kind in ("click", "drag"):
        if proc in TERMINALS:
            if not target:
                target = _hit(ctx, action.get("x", -1), action.get("y", -1))
            role = str(target.get("type", ""))
            name = _plain(f"{target.get('name', '')} {target.get('help', '')} {target.get('id', '')}")
            if kind == "click" and target and role in ("Pane", "Text", "Document", "Edit") and (
                "terminal" in name or "console" in name or "powershell" in name or role in ("Pane", "Document")
            ):
                return Risk(LOW, "enfocar el área de terminal identificada")
            return Risk(MEDIUM, "destino de terminal no identificado", uncertain=True)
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
        if proc == "explorer" and PROGRAM.search(name) and int(action.get("count", 1) or 1) > 1:
            return Risk(HIGH, f"ejecutar «{shown}»")
        # Text, rows and long links are content, not commands: "Cómo pagar menos impuestos" pays nothing.
        command = role not in ("Text", "Document", "Edit", "ListItem", "TreeItem", "DataItem") \
            and not (role == "Hyperlink" and len(name.split()) > 5)
        if command and (BUTTON.search(name) or (proc == "explorer" and OVERWRITE.search(name))):
            recycle = proc == "explorer" and re.search(r"\b(eliminar|delete)\b", name)
            if recycle and not sensitive and "papelera" not in title and "perman" not in name:
                return Risk(MEDIUM, "mover a la papelera", True)
            return Risk(HIGH, f"pulsar «{shown}»")
        if command and name.strip() and (research or PROMPT_BUTTON.search(name)) and not sensitive \
                and not private(str(focused.get("value", ""))):
            return Risk(LOW, "consulta")
        if command and SEND.search(name):
            return _send(str(focused.get("value", "")), around, task, tainted)
        if sensitive and (GENERIC_YES.search(name) or not name.strip()):
            return Risk(HIGH, f"confirmar «{shown}» en una pantalla delicada")
        if not name.strip():
            if str(action.get("name") or "").strip():
                # Clicking by name and the window did not identify that element:
                # the target is unknown, so the policy returns UNCERTAIN.
                return Risk(MEDIUM, f"no se encontró el elemento «{action['name']}»", uncertain=True)
            # A coordinate click whose target was not identified (no target at
            # all, or an element with no name/help/id) is not proven safe.
            return Risk(MEDIUM, "clic por coordenadas sin destino identificado", uncertain=True)
        if action.get("button") == "right":
            return Risk(LOW)  # only opens a menu; the menu item is checked when clicked
        return Risk(LOW)

    return Risk(HIGH, f"acción desconocida: {kind}")
