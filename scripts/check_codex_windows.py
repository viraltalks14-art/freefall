"""Check by hand that Codex with your ChatGPT sign-in works with Freefall.

    python scripts/check_codex_windows.py

Sends one short text request (no screen), which counts against your plan.
It never prints or reads your credentials.
"""

import asyncio
import sys

from freefall.providers import chatgpt
from freefall.providers.base import Message


async def turn(codex):
    provider = chatgpt.ChatGPTProvider("default", codex_bin=codex)
    reply = provider.stream([Message(role="user", content="Send exactly one line: say ready")])
    return "".join([str(getattr(part, "text", part)) async for part in reply])


def main():
    codex = chatgpt.find_codex()
    if not codex:
        print("FAIL: no trusted codex.exe. Set FREEFALL_CODEX_BIN to its full path.")
        return 1
    print(f"codex: {codex}")
    status = chatgpt.login_status(codex)
    print(f"login: {status}")
    if status != "chatgpt":
        print("FAIL: run `codex login` and choose Sign in with ChatGPT.")
        return 1
    text = asyncio.run(turn(codex)).strip()
    print(f"reply: {text!r}")
    print("OK" if text else "FAIL: empty reply")
    return 0 if text else 1


if __name__ == "__main__":
    sys.exit(main())
