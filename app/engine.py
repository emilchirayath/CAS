from __future__ import annotations

import math
import random
import secrets
from collections.abc import Callable, Mapping

from .bsm_security import BSMSecurity
from .models import (
    Alert,
    BSM,
    EngineEvent,
    EngineSnapshot,
    SecurityEvent,
    VehicleState,
)
from .threat_engine import ThreatEngine
from .v2v_radio_sim import RadioDelivery, V2VRadioSim


class V2VEngine:
    def __init__(
        self,
        key: bytes | None = None,
        comm_range_m: float = 300.0,
        seed: int | None = 42,
        observer: Callable[[EngineEvent], None] | None = None,
    ) -> None:
        self.security = BSMSecurity(secrets.token_bytes(32) if key is None else key)
        self._gps = random.Random(seed)
        self.radio = V2VRadioSim(comm_range_m=comm_range_m, seed=seed)
        self.threats = ThreatEngine()
        self._sequences: dict[str, int] = {}
        self._received: dict[str, dict[str, BSM]] = {}
        self._pending: list[RadioDelivery] = []
        self._last_states: tuple[VehicleState, ...] = ()
        self._active_alerts: tuple[Alert, ...] = ()
        self._active_alert_episodes: set[tuple[str, str, str]] = set()
        self._unique_alerts = 0
        self._total_ticks = 0
        self._channel_utilization_total = 0.0
        self._warning_lead_time_total = 0.0
        self._warning_lead_time_samples = 0
        self._last_timestamp = 0.0
        self._security_events: list[SecurityEvent] = []
        self._spoofed_packets_blocked = 0
        self._observers: list[Callable[[EngineEvent], None]] = []
        if observer is not None:
            self.add_observer(observer)

    def add_observer(self, observer: Callable[[EngineEvent], None]) -> None:
        if observer not in self._observers:
            self._observers.append(observer)

    def config(self) -> dict[str, float]:
        return {
            "gps_error_m": self.radio.gps_error_m,
            "max_latency_seconds": self.radio.max_latency_seconds,
            "obstruction_loss": self.radio.obstruction_loss,
            "decel_mps2": self.threats.decel_mps2,
            "critical_ttc_seconds": self.threats.critical_ttc_seconds,
            "warning_ttc_seconds": self.threats.prediction_horizon_seconds,
            "packet_drop_rate": self.radio.base_packet_loss,
            "comm_range_m": self.radio.comm_range_m,
            "channel_capacity_hz": self.radio.congestion_limit_hz,
        }

    def update_config(self, updates: Mapping[str, float]) -> dict[str, float]:
        current = self.config()
        unknown = set(updates) - set(current)
        if unknown:
            raise ValueError(f"Unknown configuration fields: {', '.join(sorted(unknown))}")
        candidate = {**current, **updates}
        for name, value in candidate.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"{name} must be a finite number")
        if candidate["critical_ttc_seconds"] < 0:
            raise ValueError("critical_ttc_seconds must not be negative")
        if candidate["warning_ttc_seconds"] < candidate["critical_ttc_seconds"]:
            raise ValueError(
                "warning_ttc_seconds must be at least critical_ttc_seconds"
            )
        if not 0 <= candidate["packet_drop_rate"] < 1:
            raise ValueError("packet_drop_rate must be between 0 and 1")
        if candidate["comm_range_m"] <= 0:
            raise ValueError("comm_range_m must be positive")
        if candidate["channel_capacity_hz"] <= 0:
            raise ValueError("channel_capacity_hz must be positive")

        for name, low, high in (("gps_error_m",0,2),("max_latency_seconds",0,1),
                                ("obstruction_loss",0,1),("decel_mps2",2,9)):
            if not low <= candidate[name] <= high:
                raise ValueError(f"{name} must be between {low} and {high}")
        self.radio.gps_error_m = candidate["gps_error_m"]
        self.radio.max_latency_seconds = candidate["max_latency_seconds"]
        self.radio.obstruction_loss = candidate["obstruction_loss"]
        self.threats.decel_mps2 = candidate["decel_mps2"]
        self.threats.configure(
            prediction_horizon_seconds=float(candidate["warning_ttc_seconds"]),
            critical_ttc_seconds=float(candidate["critical_ttc_seconds"]),
        )
        self.radio.configure(
            comm_range_m=float(candidate["comm_range_m"]),
            base_packet_loss=float(candidate["packet_drop_rate"]),
            congestion_limit_hz=float(candidate["channel_capacity_hz"]),
        )
        return self.config()

    def step(
        self, vehicles: list[VehicleState], now: float
    ) -> EngineSnapshot:
        if not math.isfinite(now):
            raise ValueError("Simulation timestamp must be finite")
        if now < self._last_timestamp:
            raise ValueError("Simulation timestamp must be monotonic")
        state_by_id = {vehicle.vehicle_id: vehicle for vehicle in vehicles}
        if len(state_by_id) != len(vehicles):
            raise ValueError("Vehicle IDs must be unique within a simulation tick")
        self.radio.retain_active_vehicles(set(state_by_id))

        for vehicle in vehicles:
            if not self.radio.broadcast_due(vehicle, now):
                continue
            sequence = self._sequences.get(vehicle.vehicle_id, 0) + 1
            self._sequences[vehicle.vehicle_id] = sequence
            fix = vehicle.to_dict()
            if self.radio.gps_error_m:
                for axis in ("x","y"):
                    fix[axis] += self._gps.uniform(-self.radio.gps_error_m,self.radio.gps_error_m)
            bsm = self.security.sign(
                BSM(
                    **fix, timestamp=now, sequence=sequence,
                )
            )
            self._pending.extend(
                self.radio.create_deliveries(bsm, vehicle, vehicles, now)
            )

        due = [delivery for delivery in self._pending if delivery.delivery_time <= now]
        self._pending = [
            delivery for delivery in self._pending if delivery.delivery_time > now
        ]
        for delivery in sorted(due, key=lambda d: d.delivery_time):
            if delivery.dropped or delivery.receiver_id not in state_by_id:
                continue
            result = self.security.verify(delivery.receiver_id, delivery.message, now)
            if result.accepted:
                self._received.setdefault(delivery.receiver_id, {})[
                    delivery.sender_id
                ] = delivery.message

        for receiver_id, messages in self._received.items():
            self._received[receiver_id] = {
                sender_id: message
                for sender_id, message in messages.items()
                if sender_id in state_by_id and receiver_id in state_by_id
                and now - message.timestamp <= self.security.max_age_seconds
            }
        received_snapshot = {
            receiver_id: list(messages.values())
            for receiver_id, messages in self._received.items()
        }
        alerts = self.threats.evaluate(vehicles, received_snapshot, now)
        active_episodes: set[tuple[str, str, str]] = set()
        new_episode_keys: set[tuple[str, str, str]] = set()
        new_alerts: list[Alert] = []
        for alert in alerts:
            first, second = sorted((alert.vehicle_id, alert.other_vehicle_id))
            episode = (first, second, alert.alert_type)
            active_episodes.add(episode)
            if (
                episode not in self._active_alert_episodes
                and episode not in new_episode_keys
            ):
                new_alerts.append(alert)
                new_episode_keys.add(episode)
        self._unique_alerts += len(new_alerts)
        self._warning_lead_time_total += sum(alert.ttc_seconds for alert in new_alerts)
        self._warning_lead_time_samples += len(new_alerts)
        self._active_alert_episodes = active_episodes
        self._last_states = tuple(vehicles)
        self._active_alerts = tuple(alerts)
        self._last_timestamp = now
        self._total_ticks += 1
        self._channel_utilization_total += float(
            self.radio.stats()["channel_utilization"]
        )
        snapshot = self.snapshot(tuple(new_alerts))
        self._notify(EngineEvent("tick", now, snapshot=snapshot))
        return snapshot

    def inject_spoof(
        self, receiver_id: str, message: BSM, now: float
    ) -> dict[str, object]:
        if not math.isfinite(now):
            raise ValueError("Verification timestamp must be finite")
        result = self.security.verify(receiver_id, message, now)
        event = SecurityEvent(
            timestamp=now,
            receiver_id=receiver_id,
            vehicle_id=message.vehicle_id,
            accepted=result.accepted,
            reason=result.reason,
            x=message.x,
            y=message.y,
        )
        if not result.accepted:
            self._spoofed_packets_blocked += 1
            self._security_events = ([event] + self._security_events)[:100]
            self._notify(EngineEvent("spoof_blocked", now, security_event=event))
        return {
            "accepted": result.accepted,
            "reason": result.reason,
            "spoofed_packets_blocked": self._spoofed_packets_blocked,
            "event": event.to_dict(),
        }

    def snapshot(
        self, new_alerts: tuple[Alert, ...] = ()
    ) -> EngineSnapshot:
        return EngineSnapshot(
            timestamp=self._last_timestamp,
            total_ticks=self._total_ticks,
            vehicles=self._last_states,
            reporting_peers=self.threats.reporting_peers,
            active_alerts=self._active_alerts,
            new_alerts=new_alerts,
            unique_alerts=self._unique_alerts,
            average_channel_utilization=(
                self._channel_utilization_total / self._total_ticks
                if self._total_ticks
                else None
            ),
            warning_lead_time_seconds=(
                self._warning_lead_time_total / self._warning_lead_time_samples
                if self._warning_lead_time_samples
                else None
            ),
            radio_stats=tuple(sorted(self.radio.stats().items())),
            broadcast_rates_hz=tuple(
                sorted(self.radio.effective_broadcast_rates.items())
            ),
            security_events=tuple(self._security_events),
            spoofed_packets_blocked=self._spoofed_packets_blocked,
        )

    def _notify(self, event: EngineEvent) -> None:
        for observer in tuple(self._observers):
            observer(event)
