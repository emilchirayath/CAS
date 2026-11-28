from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class VehicleState:
    vehicle_id: str
    x: float
    y: float
    speed_mps: float
    heading_rad: float
    braking: bool = False
    intersection_id: str | None = None
    occluded: bool = False
    turn_signal: str = "none"
    yaw_rate: float = 0.0
    lane_id: int | None = None
    is_disabled: bool = False

    def __post_init__(self) -> None:
        if not self.vehicle_id:
            raise ValueError("vehicle_id must not be empty")
        for name in ("x", "y", "speed_mps", "heading_rad"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)):
                raise TypeError(f"{name} must be numeric")
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if self.speed_mps < 0:
            raise ValueError("speed_mps must not be negative")
        if not isinstance(self.turn_signal, str) or self.turn_signal not in {
            "none",
            "left",
            "right",
            "hazard",
        }:
            raise ValueError("turn_signal must be none, left, right, or hazard")
        if (
            isinstance(self.yaw_rate, bool)
            or not isinstance(self.yaw_rate, (int, float))
            or not math.isfinite(self.yaw_rate)
        ):
            raise ValueError("yaw_rate must be a finite number")
        if self.lane_id is not None and (
            isinstance(self.lane_id, bool) or not isinstance(self.lane_id, int)
        ):
            raise TypeError("lane_id must be an integer or None")
        if not isinstance(self.is_disabled, bool):
            raise TypeError("is_disabled must be a boolean")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VehicleState:
        return cls(
            vehicle_id=str(data["vehicle_id"]),
            x=float(data["x"]),
            y=float(data["y"]),
            speed_mps=float(data["speed_mps"]),
            heading_rad=float(data["heading_rad"]),
            braking=bool(data.get("braking", False)),
            intersection_id=data.get("intersection_id"),
            occluded=bool(data.get("occluded", False)),
            turn_signal=data.get("turn_signal", "none"),
            yaw_rate=float(data.get("yaw_rate", 0.0)),
            lane_id=data.get("lane_id"),
            is_disabled=data.get("is_disabled", False),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BSM:
    vehicle_id: str
    timestamp: float
    sequence: int
    x: float
    y: float
    speed_mps: float
    heading_rad: float
    braking: bool
    intersection_id: str | None = None
    occluded: bool = False
    signature: str = ""
    turn_signal: str = "none"
    yaw_rate: float = 0.0
    lane_id: int | None = None
    is_disabled: bool = False

    def __post_init__(self) -> None:
        if not self.vehicle_id:
            raise ValueError("vehicle_id must not be empty")
        if self.sequence < 0:
            raise ValueError("sequence must not be negative")
        for name in (
            "timestamp",
            "x",
            "y",
            "speed_mps",
            "heading_rad",
        ):
            value = getattr(self, name)
            if not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if self.speed_mps < 0:
            raise ValueError("speed_mps must not be negative")
        if not isinstance(self.turn_signal, str) or self.turn_signal not in {
            "none",
            "left",
            "right",
            "hazard",
        }:
            raise ValueError("turn_signal must be none, left, right, or hazard")
        if (
            isinstance(self.yaw_rate, bool)
            or not isinstance(self.yaw_rate, (int, float))
            or not math.isfinite(self.yaw_rate)
        ):
            raise ValueError("yaw_rate must be a finite number")
        if self.lane_id is not None and (
            isinstance(self.lane_id, bool) or not isinstance(self.lane_id, int)
        ):
            raise TypeError("lane_id must be an integer or None")
        if not isinstance(self.is_disabled, bool):
            raise TypeError("is_disabled must be a boolean")

    def unsigned_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("signature")
        return data

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BSM:
        return cls(
            vehicle_id=str(data["vehicle_id"]),
            timestamp=float(data["timestamp"]),
            sequence=int(data["sequence"]),
            x=float(data["x"]),
            y=float(data["y"]),
            speed_mps=float(data["speed_mps"]),
            heading_rad=float(data["heading_rad"]),
            braking=bool(data["braking"]),
            intersection_id=data.get("intersection_id"),
            occluded=bool(data.get("occluded", False)),
            signature=str(data.get("signature", "")),
            turn_signal=data.get("turn_signal", "none"),
            yaw_rate=float(data.get("yaw_rate", 0.0)),
            lane_id=data.get("lane_id"),
            is_disabled=data.get("is_disabled", False),
        )

    def as_vehicle_state(self) -> VehicleState:
        return VehicleState(
            vehicle_id=self.vehicle_id,
            x=self.x,
            y=self.y,
            speed_mps=self.speed_mps,
            heading_rad=self.heading_rad,
            braking=self.braking,
            intersection_id=self.intersection_id,
            occluded=self.occluded,
            turn_signal=self.turn_signal,
            yaw_rate=self.yaw_rate,
            lane_id=self.lane_id,
            is_disabled=self.is_disabled,
        )


@dataclass(frozen=True)
class Alert:
    alert_id: str
    timestamp: float
    vehicle_id: str
    other_vehicle_id: str
    alert_type: str
    severity: str
    ttc_seconds: float
    message: str
    hazard_type: str | None = None

    def __post_init__(self) -> None:
        if self.hazard_type is None:
            object.__setattr__(self, "hazard_type", self.alert_type.lower())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SecurityEvent:
    timestamp: float
    receiver_id: str
    vehicle_id: str
    accepted: bool
    reason: str
    event_id: str = field(default_factory=lambda: uuid4().hex)
    x: float | None = None
    y: float | None = None

    def __post_init__(self) -> None:
        if (self.x is None) != (self.y is None):
            raise ValueError("Security event coordinates must both be set or omitted")
        for name in ("x", "y"):
            value = getattr(self, name)
            if value is not None and not math.isfinite(value):
                raise ValueError(f"{name} must be finite")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EngineSnapshot:
    timestamp: float
    total_ticks: int
    vehicles: tuple[VehicleState, ...]
    active_alerts: tuple[Alert, ...]
    new_alerts: tuple[Alert, ...]
    unique_alerts: int
    average_channel_utilization: float | None
    warning_lead_time_seconds: float | None
    radio_stats: tuple[tuple[str, float | int], ...]
    broadcast_rates_hz: tuple[tuple[str, float], ...]
    security_events: tuple[SecurityEvent, ...]
    spoofed_packets_blocked: int


@dataclass(frozen=True)
class EngineEvent:
    event_type: str
    timestamp: float
    snapshot: EngineSnapshot | None = None
    security_event: SecurityEvent | None = None
