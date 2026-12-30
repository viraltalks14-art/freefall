"""Shared value types used across providers, deciders, capture and the brain.

Kept dependency-free so every module (and every provider adapter) can import it.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ToolCall:
    """One provider-independent function call from a model.

    `arguments` is the parsed object when the provider sent valid JSON;
    `raw_arguments` keeps the original text so malformed calls can be reported
    without losing what the model actually sent. `error` is non-empty when the
    call could not be turned into a valid argument object.
    """

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    error: str = ""


@dataclass
class Message:
    """One chat message. `content` is plain text; images travel separately.

    Assistant messages may carry native `tool_calls`; tool result messages set
    `tool_call_id` and `name` so every provider can associate the result with
    the call that produced it.
    """

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str = ""
    name: str = ""


@dataclass
class DisplayGeometry:
    """Where a captured display sits in global screen space.

    The main display starts at (0, 0) and Y grows downward. Geometry is in
    Quartz points on macOS and physical pixels on Windows (scale 1).
    """

    display_id: int
    x: float
    y: float
    width_pt: float
    height_pt: float
    scale: float = 2.0  # backing pixels per point (Retina = 2)
    is_main: bool = True


@dataclass
class Frame:
    """One captured, downscaled, JPEG-encoded screen frame."""

    jpeg: bytes
    width: int  # screenshot pixel space the model sees (<= 1280 long edge)
    height: int
    t: float  # session clock seconds at capture
    seq: int = 0
    display: DisplayGeometry | None = None
    changed: bool = True  # passed the change gate
    diff: float = 0.0  # change score vs previous kept frame (0..255)
    label: str = ""  # e.g. "screen 1 of 2 (cursor here)"
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def mime(self) -> str:
        return "image/jpeg"

    def b64(self) -> str:
        return base64.b64encode(self.jpeg).decode("ascii")

    def data_url(self) -> str:
        return f"data:image/jpeg;base64,{self.b64()}"


@dataclass
class ToolSpec:
    """Optional function/tool description. The MVP drives models with the
    line-command grammar, so most adapters ignore tools."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
