"""Data models for mini-GUI sessions, exclusive leases, human handoff, and CUA actions."""

from __future__ import annotations

import time
from typing import Any, Literal
from pydantic import BaseModel, Field

GuiStatus = Literal["free", "busy", "needs_human", "stopped"]
BrowserEngine = Literal["auto", "chrome", "chrome-lite", "webkit", "netsurf", "none"]
OsPlatform = Literal["linux", "macos-native", "macos-wsm", "windows-wacos"]


class LeaseInfo(BaseModel):
    agent_id: str
    lease_id: str
    claimed_at: float = Field(default_factory=time.time)
    expires_at: float
    last_action: str | None = None
    last_activity_at: float = Field(default_factory=time.time)

    def is_expired(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at


class HumanRequest(BaseModel):
    reason: str
    requested_by: str
    requested_at: float = Field(default_factory=time.time)
    app_or_url: str | None = None
    resolved: bool = False
    resolved_at: float | None = None


class CursorState(BaseModel):
    x: int = 0
    y: int = 0
    last_event: str = "init"  # move | click | right_click | double_click | drag | scroll | type
    click_seq: int = 0
    updated_at: float = Field(default_factory=time.time)


class GuiSession(BaseModel):
    name: str
    display: str
    display_num: int
    width: int = 1280
    height: int = 800
    vnc_port: int
    novnc_port: int
    cdp_port: int
    os_platform: OsPlatform = "linux"
    ssh_host: str | None = None
    ssh_port: int | None = None
    ssh_user: str | None = None
    ssh_key: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    is_master: bool = False
    profile_dir: str
    dbus_address: str | None = None
    pids: dict[str, int] = Field(default_factory=dict)
    status: GuiStatus = "free"
    lease: LeaseInfo | None = None
    human_request: HumanRequest | None = None
    cursor: CursorState = Field(default_factory=CursorState)
    active_app: str | None = None
    lite: bool = False
    browser_engine: str | None = None
    rss_mb: float | None = None
    created_at: float = Field(default_factory=time.time)
    last_activity_at: float = Field(default_factory=time.time)

    @property
    def novnc_url(self) -> str:
        if self.novnc_port <= 0:
            return ""
        return (
            f"http://127.0.0.1:{self.novnc_port}/vnc.html"
            f"?autoconnect=1&resize=scale&reconnect=1&show_dot=true"
        )

    @property
    def cdp_url(self) -> str:
        if self.cdp_port <= 0:
            return ""
        return f"http://127.0.0.1:{self.cdp_port}"

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump()
        data["novnc_url"] = self.novnc_url
        data["cdp_url"] = self.cdp_url
        return data


# ---- API Request Schemas ----


class SpawnRequest(BaseModel):
    name: str | None = None
    agent_id: str | None = None
    os_platform: OsPlatform = "linux"
    ssh_host: str | None = None
    ssh_port: int | None = None
    ssh_user: str | None = None
    ssh_key: str | None = None
    width: int = 1280
    height: int = 800
    from_master: bool = True
    launch_browser: bool = True
    browser: BrowserEngine = "auto"
    lite: bool | None = None
    force_low_ram: bool = False
    url: str | None = None
    app: str | None = None
    is_master: bool = False
    ttl_seconds: int = 1800


class SimulatorBootRequest(BaseModel):
    device: str = Field(..., description="iOS Simulator UDID or device name (e.g. 'iPhone 16 Pro').")
    open_app: bool = True


class ClaimRequest(BaseModel):
    agent_id: str
    ttl_seconds: int = 1800


class ReleaseRequest(BaseModel):
    agent_id: str | None = None
    force: bool = False


class MoveRequest(BaseModel):
    x: int
    y: int
    agent_id: str | None = None
    smooth: bool = True


class ClickRequest(BaseModel):
    x: int | None = None
    y: int | None = None
    button: Literal["left", "middle", "right"] = "left"
    clicks: int = 1
    element_token: str | None = None
    pid: int | None = None
    agent_id: str | None = None
    smooth: bool = True


class SetValueRequest(BaseModel):
    element_token: str
    value: str
    pid: int | None = None
    agent_id: str | None = None


class RunStepsRequest(BaseModel):
    steps: list[dict[str, Any]]
    observe: dict[str, Any] | None = None
    agent_id: str | None = None


class VerifyStateRequest(BaseModel):
    expect: list[dict[str, Any]]
    pid: int | None = None
    window_id: int | None = None


class ZoomRequest(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    pid: int | None = None
    window_id: int | None = None


class BrowserClickRequest(BaseModel):
    ref: str
    input_route: Literal["trusted", "dom_event"] = "trusted"
    agent_id: str | None = None


class BrowserTypeRequest(BaseModel):
    ref: str
    text: str
    replace: bool = False
    enter: bool = False
    agent_id: str | None = None


class BrowserNavigateRequest(BaseModel):
    url: str
    agent_id: str | None = None


class BrowserUploadRequest(BaseModel):
    path: str
    selector: str | None = None
    agent_id: str | None = None


class DragRequest(BaseModel):
    from_x: int
    from_y: int
    to_x: int
    to_y: int
    button: Literal["left", "middle", "right"] = "left"
    agent_id: str | None = None


class ScrollRequest(BaseModel):
    x: int | None = None
    y: int | None = None
    delta_y: int = -3  # negative = scroll down, positive = scroll up
    agent_id: str | None = None


class TypeRequest(BaseModel):
    text: str
    delay_ms: int = 12
    enter: bool = False
    agent_id: str | None = None


class KeyRequest(BaseModel):
    keys: str  # e.g. "Return", "ctrl+l", "Alt+F4"
    agent_id: str | None = None


class OpenAppRequest(BaseModel):
    url: str | None = None
    browser: BrowserEngine | None = None
    app: str | None = None  # browser | galculator | mousepad | xterm | xcalc | xclock | custom command
    command: str | None = None
    cwd: str | None = None
    agent_id: str | None = None


class ExecRequest(BaseModel):
    command: str
    cwd: str | None = None
    background: bool = False
    timeout: float = 60.0
    env: dict[str, str] = Field(default_factory=dict)
    agent_id: str | None = None


class NeedHumanRequest(BaseModel):
    reason: str
    agent_id: str | None = None
    app_or_url: str | None = None


class ResumeHumanRequest(BaseModel):
    note: str | None = None


class WindowActionRequest(BaseModel):
    action: Literal[
        "tile",
        "fullscreen",
        "unfullscreen",
        "maximize",
        "left",
        "right",
        "focus",
        "close",
    ] = "tile"
    window_id: str | None = None
    title: str | None = None
    gap: int = 10
    agent_id: str | None = None
