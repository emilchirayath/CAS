from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .engine import V2VEngine
from .models import EngineSnapshot, VehicleState


class BridgeTickAdapter:
    """Convert canonical SI/radian snapshots and submit one synchronized brain tick."""

    def __init__(self, engine: V2VEngine) -> None:
        self.engine = engine

    @staticmethod
    def to_vehicle_state(
        snapshot: VehicleState | Mapping[str, Any],
    ) -> VehicleState:
        if isinstance(snapshot, VehicleState):
            return snapshot
        return VehicleState.from_dict(dict(snapshot))

    def on_synchronized_tick(
        self,
        vehicles: Iterable[VehicleState | Mapping[str, Any]],
        simulation_time: float,
    ) -> EngineSnapshot:
        states = [self.to_vehicle_state(snapshot) for snapshot in vehicles]
        return self.engine.step(states, simulation_time)
