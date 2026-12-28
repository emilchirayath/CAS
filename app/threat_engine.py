from __future__ import annotations

import math
import atexit
import json
import subprocess
import threading
from pathlib import Path

from .models import Alert, BSM, VehicleState


class _PolicyWorker:
    """Serialize requests to a stateless local JS runtime. History stays per engine."""

    def __init__(self):
        self.process = None
        self.lock = threading.Lock()
        atexit.register(self.close)

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None

    def evaluate(self, request):
        payload = json.dumps(request, allow_nan=False, separators=(",", ":"))
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                self.close()
                self.process = subprocess.Popen(
                    ["node", str(Path(__file__).with_name("safety_worker.js"))],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                    encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            proc = self.process
            timeout = threading.Timer(3, proc.kill)
            timeout.start()
            try:
                proc.stdin.write(payload + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
            finally:
                timeout.cancel()
            if not line:
                raise RuntimeError("CAS safety worker unavailable")
            result = json.loads(line)
            if "error" in result:
                raise RuntimeError(result["error"])
            return result


_worker = _PolicyWorker()


class ThreatEngine:
    def __init__(
        self,
        prediction_horizon_seconds: float = 3.0,
        eebl_horizon_seconds: float = 5.0,
        critical_ttc_seconds: float = 1.5,
        corridor_half_width_m: float = 2.5,
    ) -> None:
        for name, value in (
            ("prediction_horizon_seconds", prediction_horizon_seconds),
            ("eebl_horizon_seconds", eebl_horizon_seconds),
            ("critical_ttc_seconds", critical_ttc_seconds),
            ("corridor_half_width_m", corridor_half_width_m),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if critical_ttc_seconds > prediction_horizon_seconds:
            raise ValueError("critical_ttc_seconds must not exceed the warning horizon")
        self.prediction_horizon_seconds = prediction_horizon_seconds
        self.eebl_horizon_seconds = eebl_horizon_seconds
        self.critical_ttc_seconds = critical_ttc_seconds
        self.corridor_half_width_m = corridor_half_width_m

        self.decel_mps2 = 6.5
        self.history = []
        self.incidents = []
        self.reporting_peers = ()

    def configure(
        self,
        *,
        prediction_horizon_seconds: float,
        critical_ttc_seconds: float,
    ) -> None:
        for name, value in (
            ("prediction_horizon_seconds", prediction_horizon_seconds),
            ("critical_ttc_seconds", critical_ttc_seconds),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if critical_ttc_seconds > prediction_horizon_seconds:
            raise ValueError("critical_ttc_seconds must not exceed the warning horizon")
        self.prediction_horizon_seconds = prediction_horizon_seconds
        self.critical_ttc_seconds = critical_ttc_seconds

    def evaluate(
        self,
        vehicles: list[VehicleState],
        received: dict[str, list[BSM]],
        now: float,
    ) -> list[Alert]:
        result = _worker.evaluate({
            "now": now,
            "history": self.history,
            "config": {
                "critical_ttc_seconds": self.critical_ttc_seconds,
                "warning_ttc_seconds": self.prediction_horizon_seconds,
                "decel_mps2": self.decel_mps2,
                "eebl_horizon_seconds": self.eebl_horizon_seconds,
                "corridor_half_width_m": self.corridor_half_width_m,
            },
            "hosts": [
                {"host": host.to_dict(), "reports": [
                    message.unsigned_dict()
                    for message in received.get(host.vehicle_id, [])
                ]}
                for host in vehicles
            ],
        })
        self.reporting_peers = tuple((key, count) for key, count in result["peers"])
        self.history = result["history"]
        self.incidents = (self.incidents + result["events"])[-200:]
        return [Alert(**item) for item in result["alerts"]]
