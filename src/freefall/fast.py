"""Fast mode: whole, unambiguous orders that need no model. Anything else goes to smart mode."""

from __future__ import annotations

import re
import unicodedata

APPS = {
    "chrome",
    "google chrome",
    "edge",
    "firefox",
    "bloc de notas",
    "notepad",
    "calculadora",
    "paint",
    "explorador",
    "explorador de archivos",
    "navegador",
}
KEYS = {
    "copia": "ctrl+c",
    "copialo": "ctrl+c",
    "pega": "ctrl+v",
    "pegalo": "ctrl+v",
    "selecciona todo": "ctrl+a",
    "deshaz": "ctrl+z",
    "guarda": "ctrl+s",
    "guardalo": "ctrl+s",
    "nueva pestana": "ctrl+t",
    "abre una pestana": "ctrl+t",
    "cierra la pestana": "ctrl+w",
    "baja": "pagedown",
    "sube": "pageup",
}


def route(task: str) -> dict | None:
    text = unicodedata.normalize("NFD", task.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").strip(" .!¡")
    text = re.sub(r"^(por favor|porfa),? |,? (por favor|porfa)$", "", text)
    if text in KEYS:
        return {"action": "keys", "combo": KEYS[text]}
    m = re.fullmatch(r"(?:abre|abreme|abrir) (?:el |la )?(.+)", text)
    if m and m[1] in APPS:
        return {"action": "open", "target": m[1]}
    return None
