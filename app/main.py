from __future__ import annotations

import argparse
import asyncio
import html
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from .bridge_adapter import BridgeTickAdapter
from .engine import V2VEngine
from .metrics import MetricsLogger
from .models import BSM, EngineEvent, EngineSnapshot, VehicleState
from scenarios.blind_spot_merge import blind_spot_merge
from scenarios.blind_curve_brake import blind_curve_braking_pair
from scenarios.do_not_pass import do_not_pass
from scenarios.intersection_cross import intersection_cross
from scenarios.spoof_attack import forged_ghost_braking_packet
from scenarios.stationary_hazard import stationary_hazard
from scenarios.traffic_sudden_brake import traffic_sudden_brake_traffic
from scenarios.turn_across_path import turn_across_path
from scenarios.wrong_way_driver import wrong_way_driver


class SpoofRequest(BaseModel):
    receiver_id: str = "HOST"
    vehicle_id: str = "GHOST"
    timestamp: float | None = None
    x: float = 35.0
    y: float = 0.0


class BrainConfigUpdate(BaseModel):
    decel_mps2: float | None = None
    gps_error_m: float | None = None
    max_latency_seconds: float | None = None
    obstruction_loss: float | None = None
    critical_ttc_seconds: float | None = None
    warning_ttc_seconds: float | None = None
    packet_drop_rate: float | None = None
    comm_range_m: float | None = None
    channel_capacity_hz: float | None = None

    if hasattr(BaseModel, "model_validate"):
        model_config = {"extra": "forbid"}
    else:
        class Config:
            extra = "forbid"


class Dashboard:
    def __init__(self, engine: V2VEngine, metrics: MetricsLogger) -> None:
        self.engine = engine
        self.metrics = metrics
        self.clients: dict[WebSocket, asyncio.Queue] = {}
        self.latest: dict[str, Any] = serialize_snapshot(engine.snapshot())
        self.lock = asyncio.Lock()
        self.observer_queue: asyncio.Queue[EngineEvent] = asyncio.Queue()
        self.observer_task: asyncio.Task[None] | None = None

    def observe(self, event: EngineEvent) -> None:
        self.observer_queue.put_nowait(event)

    async def consume_observer_events(self) -> None:
        while True:
            event = await self.observer_queue.get()
            try:
                await asyncio.to_thread(self.metrics.observe, event)
            finally:
                self.observer_queue.task_done()

    async def publish(self, event: EngineSnapshot | dict[str, Any]) -> None:
        serialized = serialize_snapshot(event) if isinstance(event, EngineSnapshot) else event
        async with self.lock:
            serialized["profile"] = self.engine.config()
            self.latest = serialized
            # Slow viewers lose old frames without delaying the simulation or other viewers.
            for queue in self.clients.values():
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(serialized)


def serialize_snapshot(snapshot: EngineSnapshot) -> dict[str, Any]:
    active_alerts = [alert.to_dict() for alert in snapshot.active_alerts]
    return {
        "timestamp": snapshot.timestamp,
        "total_ticks": snapshot.total_ticks,
        "vehicles": [vehicle.to_dict() for vehicle in snapshot.vehicles],
        "alerts": active_alerts,
        "reporting_peers": dict(snapshot.reporting_peers),
        "active_alerts": active_alerts,
        "new_alerts": [alert.to_dict() for alert in snapshot.new_alerts],
        "unique_alerts": snapshot.unique_alerts,
        "average_channel_utilization": snapshot.average_channel_utilization,
        "warning_lead_time_seconds": snapshot.warning_lead_time_seconds,
        "radio": dict(snapshot.radio_stats),
        "metrics": {
            "active_alerts": len(active_alerts),
            "alerts": snapshot.unique_alerts,
            "unique_alerts": snapshot.unique_alerts,
            "spoofed_packets_blocked": snapshot.spoofed_packets_blocked,
        },
        "broadcast_rates_hz": dict(snapshot.broadcast_rates_hz),
        "security_events": [
            event.to_dict() for event in snapshot.security_events
        ],
    }


def build_report(snapshot: EngineSnapshot) -> dict[str, Any]:
    active_episodes = {
        (
            min(alert.vehicle_id, alert.other_vehicle_id),
            max(alert.vehicle_id, alert.other_vehicle_id),
            alert.alert_type,
        )
        for alert in snapshot.active_alerts
    }
    return {
        "title": "Cassie — Vehicle Safety Assistant Session Report",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "total_ticks": snapshot.total_ticks,
            "active_alerts": len(snapshot.active_alerts),
            "active_alert_episodes": len(active_episodes),
            "unique_alert_episodes": snapshot.unique_alerts,
            "warning_lead_time_seconds": snapshot.warning_lead_time_seconds,
            "spoofs_blocked": snapshot.spoofed_packets_blocked,
            "average_radio_channel_utilization": snapshot.average_channel_utilization,
        },
        "active_alert_details": [
            alert.to_dict() for alert in snapshot.active_alerts
        ],
        "recent_security_events": [
            event.to_dict() for event in snapshot.security_events[:20]
        ],
    }


def format_report_html(report: dict[str, Any]) -> str:
    summary = report["summary"]
    summary_rows = "".join(
        f"<tr><th>{html.escape(label)}</th><td>{html.escape(str(value))}</td></tr>"
        for label, value in summary.items()
    )
    security_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(event['timestamp']))}</td>"
        f"<td>{html.escape(event['vehicle_id'])}</td>"
        f"<td>{html.escape(event['receiver_id'])}</td>"
        f"<td>{html.escape(event['reason'])}</td>"
        "</tr>"
        for event in report["recent_security_events"]
    ) or '<tr><td colspan="4">No security events recorded.</td></tr>'
    alert_rows = "".join(
        "<tr>"
        f"<td>{html.escape(alert['alert_type'])}</td>"
        f"<td>{html.escape(alert['vehicle_id'])}</td>"
        f"<td>{html.escape(alert['other_vehicle_id'])}</td>"
        f"<td>{html.escape(str(round(alert['ttc_seconds'], 2)))}</td>"
        "</tr>"
        for alert in report["active_alert_details"]
    ) or '<tr><td colspan="4">No active alerts.</td></tr>'
    title = html.escape(report["title"])
    generated_at = html.escape(report["generated_at"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title><style>
body{{font:15px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#1c1c1e;max-width:900px;margin:40px auto;padding:0 24px}}
h1{{font-size:28px}}h2{{margin-top:32px;font-size:18px}}.muted{{color:#6e6e73}}
table{{width:100%;border-collapse:collapse;margin:12px 0 24px}}th,td{{padding:10px;border-bottom:1px solid #d8d8dc;text-align:left}}
th{{width:38%;background:#f2f2f7}}button{{padding:10px 16px;border:0;border-radius:20px;background:#007aff;color:#fff;font-weight:600;cursor:pointer}}
@media print{{body{{margin:0;max-width:none}}.no-print{{display:none}}}}
</style></head><body><button class="no-print" onclick="window.print()">Print report</button>
<h1>{title}</h1><p class="muted">Generated {generated_at}</p>
<h2>Session summary</h2><table>{summary_rows}</table>
<h2>Active alerts</h2><table><thead><tr><th>Type</th><th>Vehicle</th><th>Other vehicle</th><th>TTC (s)</th></tr></thead><tbody>{alert_rows}</tbody></table>
<h2>Recent security events</h2><table><thead><tr><th>Time</th><th>Vehicle</th><th>Receiver</th><th>Result</th></tr></thead><tbody>{security_rows}</tbody></table>
</body></html>"""


def create_app(engine: V2VEngine | None = None) -> FastAPI:
    v2v = engine or V2VEngine()
    metrics = MetricsLogger()
    bridge_adapter = BridgeTickAdapter(v2v)
    dashboard = Dashboard(v2v, metrics)
    v2v.add_observer(dashboard.observe)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        dashboard.observer_task = asyncio.create_task(
            dashboard.consume_observer_events()
        )
        try:
            yield
        finally:
            scenario_task = application.state.scenario_task
            if scenario_task is not None and not scenario_task.done():
                scenario_task.cancel()
                try:
                    await scenario_task
                except asyncio.CancelledError:
                    pass
            if dashboard.observer_task is not None:
                await dashboard.observer_queue.join()
                dashboard.observer_task.cancel()
                try:
                    await dashboard.observer_task
                except asyncio.CancelledError:
                    pass
                dashboard.observer_task = None

    application = FastAPI(title="V2V Middleware Dashboard", lifespan=lifespan)
    application.state.scenario_task = None
    application.state.mock_running = False
    application.state.metrics_logger = metrics

    from .assistant import router
    from .voice_access import DriverGate
    application.add_middleware(DriverGate)
    application.include_router(router)

    @application.get("/safety.js")
    async def safety_policy():
        return FileResponse(Path(__file__).parent.parent / "web_dashboard" / "safety.js", media_type="application/javascript")

    @application.get("/assistant.js")
    async def assistant_script():
        return FileResponse(Path(__file__).parent.parent / "web_dashboard" / "assistant.js", media_type="application/javascript")

    @application.get("/manifest.json")
    async def manifest():
        return FileResponse(Path(__file__).parent.parent / "web_dashboard" / "manifest.json")

    @application.get("/dashboard")
    @application.get("/")
    async def index() -> FileResponse:
        return FileResponse(Path(__file__).parent.parent / "web_dashboard" / "index.html")

    @application.get("/CAS.png")
    async def logo() -> FileResponse:
        return FileResponse(Path(__file__).parent.parent / "web_dashboard" / "CAS.png")

    @application.get("/api/state")
    async def state() -> dict[str, Any]:
        return dashboard.latest

    @application.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/api/config")
    async def get_config() -> dict[str, float]:
        return v2v.config()

    @application.post("/api/config")
    async def update_config(request: BrainConfigUpdate) -> dict[str, float]:
        updates = (
            request.model_dump(exclude_unset=True)
            if hasattr(request, "model_dump")
            else request.dict(exclude_unset=True)
        )
        try:
            profile = v2v.update_config(updates)
            await dashboard.publish(dict(dashboard.latest, new_alerts=[]))
            return profile
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @application.get("/api/report")
    async def session_report(
        report_format: str = Query("json", alias="format"),
    ) -> Response:
        if report_format not in {"json", "html"}:
            raise HTTPException(status_code=422, detail="format must be json or html")
        report = build_report(v2v.snapshot())
        report["incidents"] = v2v.threats.incidents
        if report_format == "html":
            return HTMLResponse(
                format_report_html(report),
                headers={
                    "Content-Disposition": 'inline; filename="cassie-session-report.html"'
                },
            )
        return JSONResponse(
            report,
            headers={
                "Content-Disposition": 'attachment; filename="cassie-session-report.json"'
            },
        )

    @application.post("/api/inject-spoof")
    async def inject_spoof(request: SpoofRequest) -> dict[str, object]:
        if request.timestamp is None:
            timestamp = dashboard.latest.get("timestamp", 0.0)
        else:
            timestamp = request.timestamp
        forged = BSM(
            vehicle_id=request.vehicle_id,
            timestamp=timestamp,
            sequence=999999,
            x=request.x,
            y=request.y,
            speed_mps=0.0,
            heading_rad=0.0,
            braking=True,
        )
        result = v2v.inject_spoof(request.receiver_id, forged, timestamp)
        await dashboard.publish(v2v.snapshot())
        return result

    @application.post("/api/scenario/{scenario_name}", status_code=202)
    async def start_scenario(scenario_name: str) -> dict[str, str]:
        if scenario_name not in {
            "blind_curve_brake",
            "spoof_attack",
            "traffic_sudden_brake",
            "intersection_cross",
            "turn_across_path",
            "do_not_pass",
            "blind_spot_merge",
            "wrong_way_driver",
            "stationary_hazard",
        }:
            raise HTTPException(status_code=404, detail="Unknown scenario")
        if application.state.mock_running:
            raise HTTPException(
                status_code=409,
                detail="Scenarios cannot run while the mock demo is active",
            )
        current_task = application.state.scenario_task
        if current_task is not None and not current_task.done():
            raise HTTPException(status_code=409, detail="A scenario is already running")
        application.state.scenario_task = asyncio.create_task(
            run_scenario(dashboard, scenario_name)
        )
        return {"status": "started", "scenario": scenario_name}

    @application.post("/api/tick")
    async def bridge_tick(payload: dict[str, Any]) -> dict[str, Any]:
        try:
            timestamp = float(payload["timestamp"])
            snapshot = bridge_adapter.on_synchronized_tick(
                payload["vehicles"], timestamp
            )
        except (KeyError, TypeError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        await dashboard.publish(snapshot)
        return serialize_snapshot(snapshot)

    @application.websocket("/ws")
    async def websocket(websocket: WebSocket) -> None:
        await websocket.accept()
        queue = asyncio.Queue(maxsize=4)
        dashboard.clients[websocket] = queue
        queue.put_nowait(dashboard.latest)

        async def send_frames():
            while True:
                await websocket.send_json(await queue.get())

        writer = asyncio.create_task(send_frames())
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            dashboard.clients.pop(websocket, None)
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)

    application.state.v2v_engine = v2v
    application.state.bridge_adapter = bridge_adapter
    application.state.dashboard = dashboard
    return application


app = create_app()


async def run_mock(dashboard: Dashboard, duration: float | None = None) -> None:
    start = time.monotonic()
    tick = 0
    while duration is None or time.monotonic() - start < duration:
        now = tick * 0.05
        braking = 3.0 <= now <= 6.5
        lead_speed = max(0.0, 22.0 - max(0.0, min(now - 3.0, 3.5)) * 7.5)
        host_speed = 26.0 if now < 3.5 else max(0.0, 26.0 - (now - 3.5) * 5.0)
        vehicles = [
            VehicleState("HOST", tick * 0.05 * host_speed, 0.0, host_speed, 0.0),
            VehicleState(
                "LEAD",
                90.0 + tick * 0.05 * lead_speed,
                0.0,
                lead_speed,
                0.0,
                braking=braking,
            ),
        ]
        snapshot = dashboard.engine.step(vehicles, now)
        await dashboard.publish(snapshot)
        tick += 1
        await asyncio.sleep(0.05)


async def run_scenario(dashboard: Dashboard, scenario_name: str) -> None:
    step_seconds = 0.05
    duration_seconds = {
        "blind_curve_brake": 10.0,
        "spoof_attack": 6.0,
        "traffic_sudden_brake": 4.5,
        "intersection_cross": 4.0,
        "turn_across_path": 5.0,
        "do_not_pass": 5.0,
        "blind_spot_merge": 4.5,
        "wrong_way_driver": 5.0,
        "stationary_hazard": 5.0,
    }[scenario_name]
    start_time = float(dashboard.latest.get("timestamp", 0.0)) + step_seconds
    run_id = f"{scenario_name.upper()}_{int(start_time * 1000)}"
    scenario_generators = {
        "blind_curve_brake": blind_curve_braking_pair,
        "traffic_sudden_brake": traffic_sudden_brake_traffic,
        "intersection_cross": intersection_cross,
        "turn_across_path": turn_across_path,
        "do_not_pass": do_not_pass,
        "blind_spot_merge": blind_spot_merge,
        "wrong_way_driver": wrong_way_driver,
        "stationary_hazard": stationary_hazard,
    }
    for tick in range(int(duration_seconds / step_seconds) + 1):
        elapsed = tick * step_seconds
        now = start_time + elapsed
        if scenario_name == "spoof_attack":
            vehicles = [
                VehicleState("HOST", elapsed * 15.0, 0.0, 15.0, 0.0),
                VehicleState("LEAD", 100.0 + elapsed * 12.0, 0.0, 12.0, 0.0),
            ]
        else:
            vehicles = scenario_generators[scenario_name](elapsed)
        vehicles = [
            replace(vehicle, vehicle_id=f"{run_id}_{vehicle.vehicle_id}")
            for vehicle in vehicles
        ]
        snapshot = dashboard.engine.step(vehicles, now)
        if scenario_name == "spoof_attack" and tick == 0:
            dashboard.engine.inject_spoof(
                f"{run_id}_HOST", forged_ghost_braking_packet(now), now
            )
            snapshot = dashboard.engine.snapshot()
        await dashboard.publish(snapshot)
        await asyncio.sleep(step_seconds)


async def run_server(host: str, port: int, mock: bool) -> None:
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="info"))
    if mock:
        app.state.mock_running = True
        task = asyncio.create_task(run_mock(app.state.dashboard))
        try:
            await server.serve()
        finally:
            app.state.mock_running = False
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    else:
        await server.serve()


def main() -> None:
    parser = argparse.ArgumentParser(description="V2V middleware dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--mock", action="store_true", help="Run the two-car demo")
    args = parser.parse_args()
    asyncio.run(run_server(args.host, args.port, args.mock))


if __name__ == "__main__":
    main()
