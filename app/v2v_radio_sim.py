from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .models import BSM, VehicleState


@dataclass(frozen=True)
class RadioDelivery:
    sender_id: str
    receiver_id: str
    message: BSM
    delivery_time: float
    dropped: bool
    distance_m: float


class V2VRadioSim:
    def __init__(
        self,
        comm_range_m: float = 300.0,
        base_packet_loss: float = 0.01,
        max_latency_seconds: float = 0.05,
        congestion_limit_hz: float = 300.0,
        packet_airtime_seconds: float = 0.002,
        seed: int | None = None,
    ) -> None:
        if (
            not math.isfinite(comm_range_m)
            or comm_range_m <= 0
            or not math.isfinite(base_packet_loss)
            or not 0 <= base_packet_loss < 1
            or not math.isfinite(max_latency_seconds)
            or max_latency_seconds < 0
            or not math.isfinite(congestion_limit_hz)
            or congestion_limit_hz <= 0
            or not math.isfinite(packet_airtime_seconds)
            or packet_airtime_seconds <= 0
        ):
            raise ValueError("Invalid radio or channel configuration")
        self.comm_range_m = comm_range_m
        self.base_packet_loss = base_packet_loss
        self.max_latency_seconds = max_latency_seconds
        self.congestion_limit_hz = congestion_limit_hz
        self.packet_airtime_seconds = packet_airtime_seconds
        self.gps_error_m = 0.0
        self.obstruction_loss = 0.0
        self.obstructed = 0
        self._rng = random.Random(seed)
        self._last_broadcast: dict[str, float] = {}
        self._requested_broadcast_rates: dict[str, float] = {}
        self.packets_sent = 0
        self.packets_dropped = 0
        self.packets_out_of_range = 0
        self.effective_broadcast_rates: dict[str, float] = {}

    def configure(
        self,
        *,
        comm_range_m: float,
        base_packet_loss: float,
        congestion_limit_hz: float,
    ) -> None:
        if (
            not math.isfinite(comm_range_m)
            or comm_range_m <= 0
            or not math.isfinite(base_packet_loss)
            or not 0 <= base_packet_loss < 1
            or not math.isfinite(congestion_limit_hz)
            or congestion_limit_hz <= 0
        ):
            raise ValueError("Invalid radio configuration")
        self.comm_range_m = comm_range_m
        self.base_packet_loss = base_packet_loss
        self.congestion_limit_hz = congestion_limit_hz
        self._recalculate_effective_rates()

    def broadcast_due(self, vehicle: VehicleState, now: float) -> bool:
        if not math.isfinite(now):
            raise ValueError("Broadcast time must be finite")
        desired_rate = 10.0 if vehicle.braking else 2.0
        self._requested_broadcast_rates[vehicle.vehicle_id] = desired_rate
        self._recalculate_effective_rates()
        rate = self.effective_broadcast_rates[vehicle.vehicle_id]
        last_broadcast = self._last_broadcast.get(vehicle.vehicle_id)
        if (
            last_broadcast is not None
            and now - last_broadcast + 1e-9 < 1.0 / rate
        ):
            return False
        self._last_broadcast[vehicle.vehicle_id] = now
        return True

    def retain_active_vehicles(self, active_vehicle_ids: set[str]) -> None:
        for vehicle_id in set(self._requested_broadcast_rates) - active_vehicle_ids:
            self._requested_broadcast_rates.pop(vehicle_id, None)
            self.effective_broadcast_rates.pop(vehicle_id, None)
            self._last_broadcast.pop(vehicle_id, None)
        self._recalculate_effective_rates()

    def _recalculate_effective_rates(self) -> None:
        requested_rate = sum(self._requested_broadcast_rates.values())
        load_scale = max(
            1.0,
            requested_rate / self.congestion_limit_hz,
            requested_rate * self.packet_airtime_seconds,
        )
        self.effective_broadcast_rates = {
            vehicle_id: rate / load_scale
            for vehicle_id, rate in self._requested_broadcast_rates.items()
        }

    def create_deliveries(
        self,
        message: BSM,
        sender: VehicleState,
        receivers: list[VehicleState],
        now: float,
    ) -> list[RadioDelivery]:
        deliveries: list[RadioDelivery] = []
        requested_rate = sum(self._requested_broadcast_rates.values())
        requested_utilization = requested_rate * self.packet_airtime_seconds
        capacity_utilization = min(
            1.0, self.congestion_limit_hz * self.packet_airtime_seconds
        )
        congestion = max(0.0, requested_utilization - capacity_utilization)
        for receiver in receivers:
            if receiver.vehicle_id == sender.vehicle_id:
                continue
            distance = math.hypot(receiver.x - sender.x, receiver.y - sender.y)
            if distance > self.comm_range_m:
                self.packets_out_of_range += 1
                continue
            range_loss = 0.25 * (distance / self.comm_range_m) ** 2
            blocked = sender.occluded or receiver.occluded
            self.obstructed += int(blocked)
            penalty = self.obstruction_loss if blocked else 0
            drop_probability = min(0.99, self.base_packet_loss + range_loss + congestion * 0.2 + penalty)
            dropped = self._rng.random() < drop_probability
            self.packets_sent += 1
            if dropped:
                self.packets_dropped += 1
            deliveries.append(
                RadioDelivery(
                    sender_id=sender.vehicle_id,
                    receiver_id=receiver.vehicle_id,
                    message=message,
                    delivery_time=now + self._rng.uniform(0.0, self.max_latency_seconds)*(1+penalty),
                    dropped=dropped,
                    distance_m=distance,
                )
            )
        return deliveries

    def stats(self) -> dict[str, float | int]:
        aggregate_rate = sum(self.effective_broadcast_rates.values())
        return {
            "obstructed": self.obstructed,
            "packets_sent": self.packets_sent,
            "packets_dropped": self.packets_dropped,
            "packets_out_of_range": self.packets_out_of_range,
            "aggregate_broadcast_rate_hz": aggregate_rate,
            "channel_capacity_hz": self.congestion_limit_hz,
            "channel_utilization": aggregate_rate * self.packet_airtime_seconds,
            "packet_drop_rate": (
                self.packets_dropped / self.packets_sent if self.packets_sent else 0.0
            ),
        }
