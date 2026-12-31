"""Persistent memory shared by every task of the desktop agent.

One JSON file: notes the model saves, edits and deletes by key. Secrets are
never stored. A damaged file is set aside, never silently overwritten.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .risk import EMAIL, private
from .storage import atomic_write_json, file_lock

MAX_NOTES, MAX_TEXT = 500, 1000
CREDENTIAL = re.compile(
    r"(?i)\b(contrase(ñ|n)a|password|passwd|pwd|pin|cvv|token|api[ _-]?key|secret)\b\s*(es\b|is\b|:|=)"
)
PHONE = re.compile(r"(?<![\w])(?:\+?\d{1,3}[ .()/-]?)?(?:\d[ .()/-]?){8,12}(?![\w])")


def _same(key: str) -> str:
    return " ".join(key.lower().split())


class Memory:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = file_lock(self.path)

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if (
                isinstance(data, dict)
                and len(data) <= MAX_NOTES
                and all(
                    isinstance(k, str)
                    and isinstance(v, dict)
                    and isinstance(v.get("text"), str)
                    and len(v["text"]) <= MAX_TEXT
                    for k, v in data.items()
                )
            ):
                return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, UnicodeError):
            pass
        try:
            os.replace(self.path, self.path.with_name(f"{self.path.name}.corrupt-{time.time_ns()}"))
        except OSError:
            # Keep unreadable state intact rather than overwriting evidence.
            raise ValueError("el archivo de memoria no se puede leer ni poner en cuarentena") from None
        return {}

    def _save(self, data: dict) -> None:
        atomic_write_json(self.path, data)

    @staticmethod
    def _contains_personal_data(text: str) -> bool:
        return bool(private(text) or CREDENTIAL.search(text) or EMAIL.search(text) or PHONE.search(text))

    def remember(self, key: str, text: str) -> str:
        if not isinstance(key, str) or not isinstance(text, str):
            raise ValueError("la clave y el contenido de memoria deben ser texto")
        key, text = key.strip()[:80], text.strip()[:MAX_TEXT]
        if not key or not text:
            raise ValueError("la clave y el contenido de memoria no pueden estar vacíos")
        both = f"{key}: {text}"
        if self._contains_personal_data(both):
            raise ValueError("no guardo contraseñas, claves ni datos personales de contacto")
        with self._lock:
            data = self._load()
            for old in [k for k in data if _same(k) == _same(key)]:
                del data[old]  # one note per subject: the newest text replaces it
            data[key] = {"text": text, "updated": time.strftime("%Y-%m-%d %H:%M")}
            for old in list(data)[:-MAX_NOTES]:
                del data[old]
            self._save(data)
            words = set(re.findall(r"\w{4,}", key.lower()))
            near = [k for k in data if k != key and len(words & set(re.findall(r"\w{4,}", k.lower()))) >= 2]
            warn = f". Revisa si contradice: {', '.join(near[:3])} (actualiza o usa forget)" if near else ""
            return f"guardado: {key}{warn}"

    def forget(self, key: str) -> str:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("indica la clave de la nota que quieres borrar")
        with self._lock:
            data = self._load()
            found = [k for k in data if _same(k) == _same(key[:80])]
            if not found:
                raise ValueError("no existe esa nota")
            for k in found:
                del data[k]
            self._save(data)
            return f"borrado: {key}"

    def recall(self, query: str = "", limit: int = 8) -> str:
        """Notes sharing words with `query`, best first; newest break ties."""
        if not isinstance(query, str):
            raise ValueError("la consulta de memoria debe ser texto")
        limit = min(max(int(limit), 1), 20)
        words = set(re.findall(r"\w{3,}", query.lower()))
        with self._lock:
            data = self._load()
            scored = []
            for order, (key, note) in enumerate(data.items()):
                note_words = set(re.findall(r"\w{3,}", f"{key} {note['text']}".lower()))
                hits = len(words & note_words)
                # Exact phrase and key matches outrank incidental word overlap.
                phrase = 2 if query.strip() and query.strip().lower() in f"{key} {note['text']}".lower() else 0
                scored.append((phrase, hits, order, key, note))
            scored.sort(key=lambda item: item[:3], reverse=True)
            return (
                "\n".join(
                    f"- {key} ({note.get('updated', '?')}): {note['text']}" for _, _, _, key, note in scored[:limit]
                )
                or "(vacía)"
            )
