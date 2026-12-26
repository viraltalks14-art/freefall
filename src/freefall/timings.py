"""Latency records. `python -m freefall.timings app.log` prints P50/P95 per stage."""

from __future__ import annotations

import json
import sys

MARK = "TIMING "


def emit(name: str, ms: float) -> None:
    print(MARK + json.dumps({"name": name, "ms": round(ms, 1)}), file=sys.stderr, flush=True)


def summary(lines) -> dict[str, tuple[int, float, float]]:
    seen: dict[str, list[float]] = {}
    for line in lines:
        if MARK in line:
            try:
                row = json.loads(line.split(MARK, 1)[1])
                seen.setdefault(row["name"], []).append(float(row["ms"]))
            except (ValueError, KeyError, TypeError):
                continue

    def rank(v: list[float], p: int) -> float:
        return v[max(0, -(-len(v) * p // 100) - 1)]  # nearest rank

    return {k: (len(v), rank(sorted(v), 50), rank(sorted(v), 95)) for k, v in seen.items()}


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        table = summary(f)
    for name, (n, p50, p95) in sorted(table.items(), key=lambda x: -x[1][2]):
        print(f"{name:20} n={n:<5} p50={p50:>9.1f} ms  p95={p95:>9.1f} ms")
