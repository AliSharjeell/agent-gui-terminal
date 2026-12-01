"""Unit & API integration tests for host RAM/CPU awareness, auto-lite mode, and OOM guardrails."""

from __future__ import annotations

from fastapi.testclient import TestClient

from agent_gui_terminal import resources as res_mgr
from agent_gui_terminal.orchestrator import EventBus, GuiOrchestrator
from agent_gui_terminal.server import create_app
from agent_gui_terminal.store import StateStore


def test_oci_1gb_vm_classified_as_low_ram_and_detects_critical_pressure():
    # Healthy 1 GB OCI VM (952 MiB total, 380 MiB free, load 0.3)
    healthy = res_mgr.get_host_resources(
        override_meminfo={
            "MemTotal": 952 * 1024,
            "MemAvailable": 380 * 1024,
            "SwapTotal": 2048 * 1024,
            "SwapFree": 1900 * 1024,
        },
        override_load=(0.3, 0.25, 0.2),
        override_cpu_count=1,
    )
    assert healthy["profile"] == "low_ram"
    assert healthy["pressure"] == "ok"
    assert healthy["recommended_max_guis"] == 1
    assert healthy["recommended_resolution"] == "1024x640"

    # Overloaded 1 GB OCI VM matching real swap-thrash telemetry (13 MiB free, 1.49 GiB swap used, load 23.4)
    thrashing = res_mgr.get_host_resources(
        override_meminfo={
            "MemTotal": 952 * 1024,
            "MemAvailable": 13 * 1024,
            "SwapTotal": 2048 * 1024,
            "SwapFree": 520 * 1024,
        },
        override_load=(23.4, 18.2, 12.1),
        override_cpu_count=1,
    )
    assert thrashing["profile"] == "low_ram"
    assert thrashing["pressure"] == "critical"
    assert "CRITICAL" in thrashing["advice"]


def test_low_ram_host_auto_enables_lite_and_blocks_second_gui_with_507(tmp_path):
    low_ram_snapshot = {
        "mem_total_mb": 952,
        "mem_available_mb": 420,
        "mem_used_mb": 532,
        "mem_used_pct": 55.9,
        "swap_total_mb": 2048,
        "swap_used_mb": 120,
        "load_1m": 0.4,
        "load_5m": 0.3,
        "load_15m": 0.2,
        "cpu_count": 1,
        "profile": "low_ram",
        "pressure": "ok",
        "recommended_max_guis": 1,
        "recommended_resolution": "1024x640",
        "recommended_browser": "webkit",
        "available_browsers": ["webkit"],
        "per_session_rss_mb": {},
        "advice": "Low-RAM host — run at most 1 GUI at a time.",
    }
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    orch = GuiOrchestrator(
        store=store,
        events=EventBus(),
        dry_run=True,
        resource_provider=lambda _sessions: dict(low_ram_snapshot),
    )
    client = TestClient(create_app(orchestrator=orch))

    # /api/resources exposes host telemetry
    r_res = client.get("/api/resources")
    assert r_res.status_code == 200
    assert r_res.json()["resources"]["profile"] == "low_ram"

    # First spawn auto-engages lite mode (1024x640) and webkit browser
    r1 = client.post("/api/guis", json={"name": "oci-1", "agent_id": "codex-oci"})
    assert r1.status_code == 200
    gui1 = r1.json()["gui"]
    assert gui1["lite"] is True
    assert gui1["width"] == 1024
    assert gui1["height"] == 640
    assert gui1["browser_engine"] == "webkit"
    assert "resource_warning" in r1.json()

    # Second concurrent spawn on 1 GB VM is blocked with HTTP 507 resource_pressure
    r2 = client.post("/api/guis", json={"name": "oci-2", "agent_id": "codex-oci-2"})
    assert r2.status_code == 507
    detail = r2.json()["detail"]
    assert detail["error"] == "resource_pressure"
    assert "recommended max: 1" in detail["message"]

    # Explicit force_low_ram=True allows override when user insists
    r3 = client.post(
        "/api/guis",
        json={"name": "oci-2", "agent_id": "codex-oci-2", "force_low_ram": True, "browser": "none"},
    )
    assert r3.status_code == 200
    assert r3.json()["gui"]["browser_engine"] == "none"


def test_critical_pressure_blocks_spawn_even_when_zero_guis_running(tmp_path):
    critical_snapshot = res_mgr.get_host_resources(
        override_meminfo={
            "MemTotal": 952 * 1024,
            "MemAvailable": 80 * 1024,
            "SwapTotal": 2048 * 1024,
            "SwapFree": 600 * 1024,
        },
        override_load=(12.0, 10.0, 8.0),
        override_cpu_count=1,
    )
    store = StateStore(tmp_path / "state.json", tmp_path / "state.lock")
    orch = GuiOrchestrator(
        store=store,
        events=EventBus(),
        dry_run=True,
        resource_provider=lambda _sessions: dict(critical_snapshot),
    )
    client = TestClient(create_app(orchestrator=orch))

    r = client.post("/api/guis", json={"name": "blocked", "agent_id": "a1"})
    assert r.status_code == 507
    assert r.json()["detail"]["error"] == "resource_pressure"
