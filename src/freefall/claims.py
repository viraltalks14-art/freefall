"""Checks a report's figures against the text actually read at the cited sources.

It proves that each number appears in a cited source, not that the sentence
interprets it correctly.
"""

from __future__ import annotations

import re

URL = re.compile(r"https?://[^\s|<>\"'`)\]]+")
NUMBER = re.compile(
    r"(?<![\w.,])([€$£]\s?)?(\d+(?:[.,]\d+)*)(\s?(?:%|percent|percentage|€|\$|£|EUR|USD|GBP|"
    r"millones|mill[oó]n|mil\b|million|billion|millions))?",
    re.IGNORECASE,
)
MARKED = re.compile(r"(?i)\((inferencia|estimaci[oó]n|no verificado|supuesto)[^)]*\)")


def urls(text: str) -> set[str]:
    return {u.rstrip(".,;:") for u in URL.findall(text)}


def figures(text: str) -> set[str]:
    """Canonical numeric claims, retaining currencies, percentages and scale units."""
    found = set()
    for before, number, after in NUMBER.findall(URL.sub(" ", text)):
        plain = re.sub(r"[.,](?=\d{3}(?!\d))", "", number).replace(",", ".")
        if "." in plain:
            plain = plain.rstrip("0").rstrip(".")
        year = plain.isdigit() and 1900 <= int(plain) <= 2099
        raw_unit = (before + after).strip().lower()
        unit = ""
        if "%" in raw_unit or "percent" in raw_unit or "percentage" in raw_unit:
            unit = "%"
        elif "€" in raw_unit or "eur" in raw_unit:
            unit = "EUR"
        elif "$" in raw_unit or "usd" in raw_unit:
            unit = "USD"
        elif "£" in raw_unit or "gbp" in raw_unit:
            unit = "GBP"
        elif any(token in raw_unit for token in ("million", "millón", "millones", "billions", "billion")):
            unit = "SCALE"
        elif re.search(r"\bmil\b", raw_unit):
            unit = "THOUSAND"
        if before or after or (len(plain) > 1 and not year):
            found.add(f"{plain}:{unit}" if unit else plain)
    return found


def unsupported(report: str, texts: dict[str, str]) -> list[str]:
    """Lines with a figure that no source cited on that line contains."""
    wrong = []
    for line in report.splitlines():
        line = re.sub(r"^\s*(#+\s*)?(\d+[.)]\s+)?", "", line)
        needed = figures(line)
        if not needed or MARKED.search(line):
            continue
        known = set()
        for url in urls(line):
            known |= figures(texts.get(url, ""))
        if not needed <= known:
            wrong.append(line.strip()[:120])
    return wrong
