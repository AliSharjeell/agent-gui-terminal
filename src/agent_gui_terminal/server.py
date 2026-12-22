"""FastAPI daemon for agent-gui-terminal: REST API, SSE live events, and minimal dark-zinc web view."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, cua_bridge, mobile_bridge
from .config import DAEMON_HOST, DAEMON_PORT
from .models import (
    BrowserClickRequest,
    BrowserNavigateRequest,
    BrowserTypeRequest,
    BrowserUploadRequest,
    ClaimRequest,
    ClickRequest,
    DragRequest,
    ExecRequest,
    KeyRequest,
    MoveRequest,
    NeedHumanRequest,
    OpenAppRequest,
    ReleaseRequest,
    ResumeHumanRequest,
    RunStepsRequest,
    ScrollRequest,
    SetValueRequest,
    SimulatorBootRequest,
    SpawnRequest,
    TypeRequest,
    VerifyStateRequest,
    WindowActionRequest,
    ZoomRequest,
)
from .orchestrator import EventBus, GuiOrchestrator
from .resources import ResourcePressureError
from .store import GuiNotFoundError, HumanInterventionRequiredError, LeaseConflictError

WEB_DIR = Path(__file__).parent / "web"


class CuaToolCallRequest(BaseModel):
    tool: str
    arguments: dict[str, Any] = {}
    agent_id: str | None = None


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, GuiNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, LeaseConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "error": "lease_conflict",
                "gui": exc.gui_name,
                "owner": exc.owner,
                "message": str(exc),
            },
        )
    if isinstance(exc, HumanInterventionRequiredError):
        return HTTPException(
            status_code=423,
            detail={
                "error": "needs_human",
                "gui": exc.gui_name,
                "reason": exc.reason,
                "novnc_url": exc.novnc_url,
                "message": str(exc),
            },
        )
    if isinstance(exc, ResourcePressureError):
        return HTTPException(
            status_code=507,
            detail={
                "error": "resource_pressure",
                "message": str(exc),
                "resources": exc.snapshot,
            },
        )
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


def create_app(orchestrator: GuiOrchestrator | None = None) -> FastAPI:
    events = orchestrator.events if orchestrator else EventBus()
    orch = orchestrator or GuiOrchestrator(events=events)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        events.bind_loop(asyncio.get_running_loop())
        orch.reconcile_sessions()
        idle_seconds = float(os.environ.get("AGUI_IDLE_SLEEP_SECONDS", "600"))

        async def _idle_sleep_watcher() -> None:
            while True:
                await asyncio.sleep(30)
                try:
                    await asyncio.to_thread(orch.sleep_idle_sessions, idle_seconds)
                except Exception:
                    pass

        reaper = asyncio.create_task(_idle_sleep_watcher()) if idle_seconds > 0 and not orch.dry_run else None
        try:
            yield
        finally:
            if reaper is not None:
                reaper.cancel()
                try:
                    await reaper
                except asyncio.CancelledError:
                    pass

    app = FastAPI(
        title="agent-gui-terminal",
        version=__version__,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        index_path = WEB_DIR / "index.html"
        if not index_path.exists():
            return HTMLResponse("<html><body>agent-gui-terminal daemon running</body></html>")
        return HTMLResponse(index_path.read_text(encoding="utf-8"))

    @app.get("/api/ping")
    def ping() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        sessions = orch.list_sessions()
        active = [s for s in sessions if s.lease is not None or s.status in ("busy", "needs_human")]
        return {
            "ok": True,
            "version": __version__,
            "sessions_total": len(sessions),
            "sessions_active": len(active),
            "cua_driver_installed": bool(cua_bridge.find_cua_driver()),
            "resources": orch.get_resources(sessions),
        }

    @app.get("/api/resources")
    def api_resources() -> dict[str, Any]:
        sessions = orch.list_sessions()
        return {"resources": orch.get_resources(sessions)}

    @app.get("/api/platforms")
    def api_platforms() -> dict[str, Any]:
        return {"platforms": orch.list_platforms()}

    @app.post("/api/platforms/wsm/launch-manager")
    def api_launch_wsm_manager() -> dict[str, Any]:
        try:
            return macos_bridge.launch_wsm_manager()
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/devices")
    def api_list_devices(session: str | None = Query(default=None)) -> dict[str, Any]:
        android = mobile_bridge.list_android_devices()
        ios_usb = mobile_bridge.list_physical_ios_devices()
        harnesses = mobile_bridge.detect_mobile_harnesses()
        ios_devices: list[dict[str, Any]] = []
        ios_error: str | None = None
        if session:
            try:
                sim = orch.list_simulators(session)
                ios_devices = [
                    {
                        "id": f"ios:{d.get('udid')}",
                        "udid": d.get("udid"),
                        "platform": "ios",
                        "kind": "simulator",
                        "name": d.get("name"),
                        "runtime": d.get("runtime"),
                        "state": d.get("state"),
                        "online": d.get("state") == "Booted",
                        "session": session,
                        "harness": harnesses["recommended_ios"],
                    }
                    for d in sim.get("devices", [])
                ]
                ios_error = sim.get("error")
            except Exception as exc:
                ios_error = str(exc)
        return {
            "ok": True,
            "devices": [*android["devices"], *ios_usb["devices"], *ios_devices],
            "android": android,
            "ios_usb": ios_usb,
            "ios": {"devices": ios_devices, "error": ios_error},
            "harnesses": harnesses,
        }

    @app.get("/api/devices/ios-usb/{udid}/screenshot")
    def api_ios_usb_screenshot(
        udid: str,
        fmt: str = Query(default="jpeg"),
        max_width: int = Query(default=480),
        quality: int = Query(default=72),
    ) -> Response:
        try:
            raw = mobile_bridge.physical_ios_screenshot_bytes(udid, fmt=fmt, max_width=max_width, quality=quality)
            media = "image/png" if fmt.lower() == "png" else "image/jpeg"
            return Response(content=raw, media_type=media, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/ios-usb/{udid}/open")
    def api_ios_usb_open(udid: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.physical_ios_launch_app(udid, str(body.get("bundle_id") or body.get("app") or body.get("target") or ""))
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/create-lightweight")
    def api_create_lightweight_android(body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = body or {}
        try:
            return mobile_bridge.create_lightweight_android_avd(
                name=str(payload.get("name") or mobile_bridge.DEFAULT_LIGHTWEIGHT_AVD),
                system_image=str(payload.get("system_image") or mobile_bridge.DEFAULT_LIGHTWEIGHT_IMAGE),
                ram_mb=int(payload.get("ram_mb") or 1536),
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/boot")
    def api_boot_android(body: dict[str, Any]) -> dict[str, Any]:
        avd_name = str(body.get("avd_name") or body.get("name") or "").strip()
        if not avd_name:
            raise HTTPException(status_code=400, detail="Provide avd_name.")
        try:
            return mobile_bridge.start_android_avd(
                avd_name,
                lightweight=bool(body.get("lightweight", True)),
                ram_mb=int(body.get("ram_mb") or 1536),
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/stop")
    def api_stop_android(serial: str) -> dict[str, Any]:
        try:
            return mobile_bridge.stop_android_device(serial)
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/devices/android/{serial}/state")
    def api_android_state(
        serial: str,
        query: str | None = Query(default=None),
        limit: int = Query(default=50),
    ) -> dict[str, Any]:
        try:
            return mobile_bridge.android_inspect_ui(serial, query=query, limit=limit)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/tap")
    def api_android_tap(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.android_tap(
                serial,
                x=int(body["x"]) if body.get("x") is not None else None,
                y=int(body["y"]) if body.get("y") is not None else None,
                ref=str(body["ref"]) if body.get("ref") else None,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/type")
    def api_android_type(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.android_type(
                serial,
                str(body.get("text") or ""),
                enter=bool(body.get("enter", False)),
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/swipe")
    def api_android_swipe(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.android_swipe(
                serial,
                int(body["x1"]),
                int(body["y1"]),
                int(body["x2"]),
                int(body["y2"]),
                duration_ms=int(body.get("duration_ms") or 220),
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/key")
    def api_android_key(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.android_key(serial, str(body.get("key") or "HOME"))
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/devices/android/{serial}/open")
    def api_android_open(serial: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return mobile_bridge.android_open_app(serial, str(body.get("target") or body.get("app") or body.get("url") or ""))
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/devices/android/{serial}/screenshot")
    def api_android_screenshot(
        serial: str,
        fmt: str = Query(default="jpeg"),
        max_width: int = Query(default=480),
        quality: int = Query(default=72),
    ) -> Response:
        try:
            raw = mobile_bridge.android_screenshot_bytes(serial, fmt=fmt, max_width=max_width, quality=quality)
            media = "image/png" if fmt.lower() == "png" else "image/jpeg"
            return Response(content=raw, media_type=media, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/simulators/{udid}/screenshot")
    def api_ios_screenshot(
        name: str,
        udid: str,
        fmt: str = Query(default="jpeg"),
        max_width: int = Query(default=480),
        quality: int = Query(default=72),
    ) -> Response:
        try:
            session = orch.get(name)
            raw = mobile_bridge.ios_screenshot_bytes(session, udid, fmt=fmt, max_width=max_width, quality=quality)
            media = "image/png" if fmt.lower() == "png" else "image/jpeg"
            return Response(content=raw, media_type=media, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/simulators/{udid}/open")
    def api_ios_open(name: str, udid: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            session = orch.get(name)
            return mobile_bridge.ios_open_app(session, udid, str(body.get("target") or body.get("app") or body.get("url") or ""))
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/simulators/{udid}/tap")
    def api_ios_tap(name: str, udid: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            session = orch.get(name)
            return mobile_bridge.ios_tap(session, udid, int(body["x"]), int(body["y"]))
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/simulators/{udid}/type")
    def api_ios_type(name: str, udid: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            session = orch.get(name)
            return mobile_bridge.ios_type(session, udid, str(body.get("text") or ""))
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis")
    def list_guis(
        active_only: bool = Query(default=False),
        needs_human: bool = Query(default=False),
    ) -> dict[str, Any]:
        sessions = orch.list_sessions(active_only=active_only, needs_human_only=needs_human)
        return {
            "guis": [s.to_public_dict() for s in sessions],
            "resources": orch.get_resources(sessions),
        }

    @app.post("/api/guis")
    def spawn_gui(req: SpawnRequest) -> dict[str, Any]:
        try:
            session = orch.spawn(
                name=req.name,
                agent_id=req.agent_id,
                os_platform=req.os_platform,
                ssh_host=req.ssh_host,
                ssh_port=req.ssh_port,
                ssh_user=req.ssh_user,
                ssh_key=req.ssh_key,
                width=req.width,
                height=req.height,
                from_master=req.from_master,
                launch_browser=req.launch_browser,
                browser=req.browser,
                lite=req.lite,
                force_low_ram=req.force_low_ram,
                url=req.url,
                app=req.app,
                is_master=req.is_master,
                ttl_seconds=req.ttl_seconds,
            )
            out: dict[str, Any] = {"gui": session.to_public_dict()}
            if orch._last_spawn_warning:
                out["resource_warning"] = orch._last_spawn_warning
            return out
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}")
    def get_gui(name: str) -> dict[str, Any]:
        try:
            return {"gui": orch.get(name).to_public_dict()}
        except Exception as exc:
            raise _map_error(exc)

    @app.delete("/api/guis/{name}")
    def stop_gui(
        name: str,
        agent_id: str | None = Query(default=None),
        force: bool = Query(default=False),
    ) -> dict[str, Any]:
        try:
            return orch.stop(name, agent_id=agent_id, force=force)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/claim")
    def claim_gui(name: str, req: ClaimRequest) -> dict[str, Any]:
        try:
            session = orch.claim(name, agent_id=req.agent_id, ttl_seconds=req.ttl_seconds)
            return {"gui": session.to_public_dict()}
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/release")
    def release_gui(name: str, req: ReleaseRequest) -> dict[str, Any]:
        try:
            session = orch.release(name, agent_id=req.agent_id, force=req.force)
            return {"gui": session.to_public_dict()}
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/need-human")
    def need_human(name: str, req: NeedHumanRequest) -> dict[str, Any]:
        try:
            return orch.need_human(
                name,
                reason=req.reason,
                agent_id=req.agent_id,
                app_or_url=req.app_or_url,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/resume")
    def resume_human(name: str, _req: ResumeHumanRequest | None = None) -> dict[str, Any]:
        try:
            session = orch.resume_human(name)
            return {"gui": session.to_public_dict()}
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/sync-back")
    def sync_back(name: str) -> dict[str, Any]:
        try:
            return orch.sync_to_master(name)
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/simulators")
    def api_list_simulators(name: str) -> dict[str, Any]:
        try:
            return orch.list_simulators(name)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/simulators/boot")
    def api_boot_simulator(name: str, req: SimulatorBootRequest) -> dict[str, Any]:
        try:
            return orch.boot_simulator(name, req.device, open_app=req.open_app)
        except Exception as exc:
            raise _map_error(exc)

    # ---- CUA driver action endpoints ----

    @app.post("/api/guis/{name}/move")
    def api_move(name: str, req: MoveRequest) -> dict[str, Any]:
        try:
            return orch.move(name, req.x, req.y, agent_id=req.agent_id, smooth=req.smooth)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/click")
    def api_click(name: str, req: ClickRequest) -> dict[str, Any]:
        try:
            return orch.click(
                name,
                req.x,
                req.y,
                button=req.button,
                clicks=req.clicks,
                element_token=req.element_token,
                pid=req.pid,
                agent_id=req.agent_id,
                smooth=req.smooth,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/set-value")
    def api_set_value(name: str, req: SetValueRequest) -> dict[str, Any]:
        try:
            return orch.set_value(
                name,
                req.element_token,
                req.value,
                pid=req.pid,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/steps")
    def api_run_steps(name: str, req: RunStepsRequest) -> dict[str, Any]:
        try:
            return orch.run_steps(
                name,
                req.steps,
                observe=req.observe,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/verify")
    def api_verify(name: str, req: VerifyStateRequest) -> dict[str, Any]:
        try:
            return orch.verify_state(
                name,
                req.expect,
                pid=req.pid,
                window_id=req.window_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/zoom")
    def api_zoom(name: str, req: ZoomRequest) -> Response:
        try:
            raw = orch.zoom_region(
                name,
                req.x1,
                req.y1,
                req.x2,
                req.y2,
                pid=req.pid,
                window_id=req.window_id,
            )
            return Response(
                content=raw,
                media_type="image/jpeg",
                headers={"Cache-Control": "no-store"},
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/parse")
    def api_parse(name: str) -> dict[str, Any]:
        try:
            return orch.parse_screen(name)
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/browser/state")
    def api_browser_state(
        name: str,
        query: str | None = Query(default=None),
        max_refs: int = Query(default=60),
    ) -> dict[str, Any]:
        try:
            return orch.browser_state(name, query=query, max_refs=max_refs)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/browser/click")
    def api_browser_click(name: str, req: BrowserClickRequest) -> dict[str, Any]:
        try:
            return orch.browser_click(name, req.ref, agent_id=req.agent_id, input_route=req.input_route)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/browser/type")
    def api_browser_type(name: str, req: BrowserTypeRequest) -> dict[str, Any]:
        try:
            return orch.browser_type(
                name,
                req.ref,
                req.text,
                replace=req.replace,
                enter=req.enter,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/browser/navigate")
    def api_browser_navigate(name: str, req: BrowserNavigateRequest) -> dict[str, Any]:
        try:
            return orch.browser_navigate(name, req.url, agent_id=req.agent_id)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/openbua")
    def api_openbua_command(name: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            agent_id = body.get("agent_id")
            payload = {
                "op": body.get("op"),
                "args": body.get("args") if isinstance(body.get("args"), dict) else {},
            }
            return orch.openbua_command(
                name,
                payload,
                agent_id=str(agent_id) if agent_id else None,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/drag")
    def api_drag(name: str, req: DragRequest) -> dict[str, Any]:
        try:
            return orch.drag(
                name,
                req.from_x,
                req.from_y,
                req.to_x,
                req.to_y,
                button=req.button,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/scroll")
    def api_scroll(name: str, req: ScrollRequest) -> dict[str, Any]:
        try:
            return orch.scroll(name, req.delta_y, x=req.x, y=req.y, agent_id=req.agent_id)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/type")
    def api_type(name: str, req: TypeRequest) -> dict[str, Any]:
        try:
            return orch.type_text(
                name,
                req.text,
                delay_ms=req.delay_ms,
                enter=req.enter,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/key")
    def api_key(name: str, req: KeyRequest) -> dict[str, Any]:
        try:
            return orch.press_key(name, req.keys, agent_id=req.agent_id)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/open")
    def api_open(name: str, req: OpenAppRequest) -> dict[str, Any]:
        try:
            return orch.open_in_gui(
                name,
                url=req.url,
                browser=req.browser,
                app=req.app,
                command=req.command,
                cwd=req.cwd,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/exec")
    def api_exec(name: str, req: ExecRequest) -> dict[str, Any]:
        try:
            return orch.exec_command(
                name,
                req.command,
                cwd=req.cwd,
                background=req.background,
                timeout=req.timeout,
                env=req.env,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/logs")
    def api_logs(
        name: str,
        proc: str | None = Query(default=None),
        lines: int = Query(default=80),
    ) -> dict[str, Any]:
        try:
            return orch.get_logs(name, proc=proc, lines=lines)
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/screenshot")
    def api_screenshot(
        name: str,
        fmt: str = Query(default="png"),
        max_width: int | None = Query(default=None),
        quality: int = Query(default=75),
    ) -> Response:
        try:
            raw = orch.screenshot(name, fmt=fmt, max_width=max_width, quality=quality)
            media = "image/jpeg" if fmt.lower() in ("jpg", "jpeg") else "image/png"
            return Response(
                content=raw,
                media_type=media,
                headers={"Cache-Control": "no-store"},
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/state")
    def api_state(name: str) -> dict[str, Any]:
        try:
            return orch.inspect_state(name)
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/guis/{name}/cua-doctor")
    def api_cua_doctor(name: str) -> dict[str, Any]:
        try:
            return orch.cua_doctor(name)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/browser/upload")
    def api_browser_upload(name: str, req: BrowserUploadRequest) -> dict[str, Any]:
        try:
            return orch.browser_upload(
                name,
                req.path,
                selector=req.selector,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/cua-tool")
    def api_cua_tool(name: str, req: CuaToolCallRequest) -> dict[str, Any]:
        try:
            return orch.cua_tool(name, req.tool, req.arguments, agent_id=req.agent_id)
        except Exception as exc:
            raise _map_error(exc)

    @app.post("/api/guis/{name}/window")
    def api_window(name: str, req: WindowActionRequest) -> dict[str, Any]:
        try:
            return orch.window_action(
                name,
                req.action,
                window_id=req.window_id,
                title=req.title,
                gap=req.gap,
                agent_id=req.agent_id,
            )
        except Exception as exc:
            raise _map_error(exc)

    @app.get("/api/events")
    async def api_events(request: Request) -> StreamingResponse:
        """Server-Sent Events stream for real-time GUI updates and low-CPU cursor animations."""
        queue = events.subscribe()

        async def stream():
            try:
                # Send initial snapshot immediately
                initial = {
                    "type": "snapshot",
                    "guis": [s.to_public_dict() for s in orch.list_sessions()],
                }
                yield f"data: {json.dumps(initial)}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"data: {json.dumps(msg)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                events.unsubscribe(queue)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


app = create_app()


def run_server() -> None:
    uvicorn.run(
        "agent_gui_terminal.server:app",
        host=DAEMON_HOST,
        port=DAEMON_PORT,
        log_level="warning",
    )


if __name__ == "__main__":
    run_server()
