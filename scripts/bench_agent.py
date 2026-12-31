"""SIMULATED comparison of model calls and time, old agent vs new. Not a Windows or network measurement.

python scripts/bench_agent.py OLD_agent.py
"""

import asyncio
import contextlib
import importlib.util
import io
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from freefall import agent as new  # noqa: E402

MODEL_S, WINDOW_S = 1.5, 0.05  # assumed latencies
STEPS = [
    {"action": "open", "target": "chrome"},
    {"action": "keys", "combo": "ctrl+l"},
    {"action": "type", "text": "diseño web precios"},
    {"action": "keys", "combo": "enter"},
]


class Model:
    def __init__(self):
        self.calls, self.done = 0, 0

    async def stream(self, messages, images=()):
        self.calls += 1
        await asyncio.sleep(MODEL_S)
        if "check another agent" in messages[0].content:
            yield json.dumps({"action": "verdict", "status": "verified", "evidence": "ok"})
            return
        for a in STEPS[self.done :] + [{"action": "done"}]:
            yield json.dumps(a) + "\n"


async def measure(module, task):
    model = Model()

    async def window(m):
        await asyncio.sleep(WINDOW_S)
        if m["type"] == "act":
            model.done += 1
        return {"ok": True, "window": 1, "front_process": "chrome", "front_title": "Google", "info": "ok"}

    began = time.perf_counter()
    with contextlib.redirect_stderr(io.StringIO()):
        await module.Agent(model, window).run(task)
    return model.calls, time.perf_counter() - began


async def main():
    spec = importlib.util.spec_from_file_location("freefall.agent_old", sys.argv[1])
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    print("SIMULADO: modelo 1,5 s por llamada, ventana 50 ms por mensaje")
    for task in ("abre chrome", "abre chrome y busca precios de diseño web"):
        for name, module in (("antes", old), ("ahora", new)):
            calls, seconds = await measure(module, task)
            print(f"{name}: '{task}' llamadas={calls} tiempo={seconds:.2f}s")


asyncio.run(main())
