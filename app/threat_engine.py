from __future__ import annotations

import math
import uuid

from .models import Alert, BSM, VehicleState


class ThreatEngine:
    TURN_SIGNALS = {"left", "right"}
    SPECIAL_HAZARD_HORIZON_SECONDS = 6.0
    STATIONARY_HAZARD_HORIZON_SECONDS = 10.0
    STATIONARY_HAZARD_RANGE_M = 250.0
    VEHICLE_COLLISION_RADIUS_M = 4.0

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
        alerts: list[Alert] = []
        for host in vehicles:
            neighbors = {
                message.vehicle_id: message.as_vehicle_state()
                for message in received.get(host.vehicle_id, [])
                if message.vehicle_id != host.vehicle_id
            }
            for other in neighbors.values():
                ttc = self._collision_time(host, other)
                corridor_aligned = self._corridor_aligned(host, other)
                if (
                    corridor_aligned
                    and ttc is not None
                    and ttc <= self.critical_ttc_seconds
                ):
                    alerts.append(
                        self._make_alert(
                            host,
                            other,
                            now,
                            "COLLISION_WARNING",
                            "critical",
                            ttc,
                            "Collision alert",
                        )
                    )
                    continue

                hazard = self._detect_special_hazard(
                    host, other, list(neighbors.values()), now
                )
                if hazard is not None:
                    alerts.append(hazard)
                    continue

                if not corridor_aligned or ttc is None:
                    continue
                alert_horizon = self.prediction_horizon_seconds
                if other.braking:
                    alert_horizon = max(
                        alert_horizon, self.eebl_horizon_seconds
                    )
                if ttc > alert_horizon:
                    continue
                if host.occluded or other.occluded:
                    alert_type, severity = "BLIND_CURVE_WARNING", "high"
                elif (
                    host.intersection_id
                    and host.intersection_id == other.intersection_id
                ):
                    alert_type, severity = "INTERSECTION_WARNING", "high"
                elif other.braking and ttc <= self.eebl_horizon_seconds:
                    alert_type, severity = "EEBL", "high"
                elif ttc <= self.prediction_horizon_seconds:
                    alert_type, severity = "ADVISORY", "medium"
                else:
                    continue
                alerts.append(
                    self._make_alert(
                        host,
                        other,
                        now,
                        alert_type,
                        severity,
                        ttc,
                        f"{alert_type.replace('_', ' ').title()} from {other.vehicle_id}",
                    )
                )
        return alerts

    def _detect_special_hazard(
        self,
        host: VehicleState,
        other: VehicleState,
        neighbors: list[VehicleState],
        now: float,
    ) -> Alert | None:
        stationary_ttc = self._stationary_hazard_ttc(host, other)
        if stationary_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "STATIONARY_HAZARD",
                "high",
                stationary_ttc,
                "Stationary hazard",
            )

        do_not_pass_ttc = self._do_not_pass_ttc(host, other, neighbors)
        if do_not_pass_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "DO_NOT_PASS",
                "high",
                do_not_pass_ttc,
                "Do not pass",
            )

        blind_spot_ttc = self._blind_spot_ttc(host, other)
        if blind_spot_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "BLIND_SPOT_LANE_CHANGE",
                "high",
                blind_spot_ttc,
                "Blind spot lane change",
            )

        turn_across_ttc = self._turn_across_path_ttc(host, other)
        if turn_across_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "TURN_ACROSS_PATH",
                "high",
                turn_across_ttc,
                "Turn across path",
            )

        wrong_way_ttc = self._wrong_way_ttc(host, other)
        if wrong_way_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "WRONG_WAY_DRIVER",
                "critical",
                wrong_way_ttc,
                "Wrong-way driver",
            )

        intersection_ttc = self._intersection_conflict_ttc(host, other)
        if intersection_ttc is not None:
            return self._make_alert(
                host,
                other,
                now,
                "INTERSECTION_CONFLICT",
                "high",
                intersection_ttc,
                "Intersection conflict",
            )
        return None

    @staticmethod
    def _make_alert(
        host: VehicleState,
        other: VehicleState,
        now: float,
        alert_type: str,
        severity: str,
        ttc: float,
        message: str,
    ) -> Alert:
        return Alert(
            alert_id=str(uuid.uuid4()),
            timestamp=now,
            vehicle_id=host.vehicle_id,
            other_vehicle_id=other.vehicle_id,
            alert_type=alert_type,
            severity=severity,
            ttc_seconds=ttc,
            message=message,
            hazard_type=alert_type.lower(),
        )

    def _corridor_aligned(
        self, first: VehicleState, second: VehicleState
    ) -> bool:
        if (
            first.intersection_id
            and first.intersection_id == second.intersection_id
        ):
            return True
        if self._same_lane_or_corridor(first, second):
            return True
        heading_delta = self._heading_difference(first, second)
        return abs(math.cos(heading_delta)) < math.cos(math.radians(35.0))

    def _same_lane_or_corridor(
        self, first: VehicleState, second: VehicleState
    ) -> bool:
        if first.lane_id is not None and second.lane_id is not None:
            return first.lane_id == second.lane_id
        _, lateral = self._relative_coordinates(first, second)
        return abs(lateral) <= self.corridor_half_width_m

    @staticmethod
    def _heading_difference(first: VehicleState, second: VehicleState) -> float:
        difference = first.heading_rad - second.heading_rad
        return abs((difference + math.pi) % (2.0 * math.pi) - math.pi)

    @staticmethod
    def _relative_coordinates(
        reference: VehicleState, other: VehicleState
    ) -> tuple[float, float]:
        dx, dy = other.x - reference.x, other.y - reference.y
        longitudinal = math.cos(reference.heading_rad) * dx + math.sin(
            reference.heading_rad
        ) * dy
        lateral = -math.sin(reference.heading_rad) * dx + math.cos(
            reference.heading_rad
        ) * dy
        return longitudinal, lateral

    def _intersection_conflict_ttc(
        self, host: VehicleState, other: VehicleState
    ) -> float | None:
        if host.intersection_id and host.intersection_id == other.intersection_id:
            return None
        if abs(math.sin(self._heading_difference(host, other))) <= 0.5:
            return None
        host_vx = host.speed_mps * math.cos(host.heading_rad)
        host_vy = host.speed_mps * math.sin(host.heading_rad)
        other_vx = other.speed_mps * math.cos(other.heading_rad)
        other_vy = other.speed_mps * math.sin(other.heading_rad)
        if min(host.speed_mps, other.speed_mps) <= 0.1:
            return None
        dx, dy = other.x - host.x, other.y - host.y
        denominator = host_vx * other_vy - host_vy * other_vx
        if abs(denominator) < 1e-9:
            return None
        host_time = (dx * other_vy - dy * other_vx) / denominator
        other_time = (dx * host_vy - dy * host_vx) / denominator
        if (
            host_time < 0
            or other_time < 0
            or host_time > self.prediction_horizon_seconds
            or other_time > self.prediction_horizon_seconds
            or abs(host_time - other_time) >= 1.5
        ):
            return None
        return max(host_time, other_time)

    def _turn_across_path_ttc(
        self, host: VehicleState, other: VehicleState
    ) -> float | None:
        if self._heading_difference(host, other) <= 2.2:
            return None
        host_turning = (
            host.turn_signal in self.TURN_SIGNALS or abs(host.yaw_rate) > 0.15
        )
        other_turning = (
            other.turn_signal in self.TURN_SIGNALS or abs(other.yaw_rate) > 0.15
        )
        if not host_turning and not other_turning:
            return None
        _, lateral = self._relative_coordinates(host, other)
        if abs(lateral) > max(8.0, self.corridor_half_width_m * 2.0):
            return None
        ttc = self._approach_time(host, other)
        if ttc is None or ttc > self.SPECIAL_HAZARD_HORIZON_SECONDS:
            return None
        return ttc

    def _do_not_pass_ttc(
        self,
        host: VehicleState,
        oncoming: VehicleState,
        neighbors: list[VehicleState],
    ) -> float | None:
        if host.turn_signal not in self.TURN_SIGNALS:
            return None
        if self._heading_difference(host, oncoming) <= 2.4:
            return None
        oncoming_longitudinal, oncoming_lateral = self._relative_coordinates(
            host, oncoming
        )
        if (
            oncoming_longitudinal <= 0
            or oncoming_longitudinal > 250.0
            or abs(oncoming_lateral) > 10.0
        ):
            return None
        has_slow_lead = any(
            lead.vehicle_id != oncoming.vehicle_id
            and lead.speed_mps < host.speed_mps - 2.0
            and self._relative_coordinates(host, lead)[0] > 0
            and self._same_lane_or_corridor(host, lead)
            for lead in neighbors
        )
        if not has_slow_lead:
            return None
        ttc = self._approach_time(host, oncoming)
        if ttc is None or ttc > 8.0:
            return None
        return ttc

    def _blind_spot_ttc(
        self, host: VehicleState, other: VehicleState
    ) -> float | None:
        if host.turn_signal not in self.TURN_SIGNALS:
            return None
        longitudinal, lateral = self._relative_coordinates(host, other)
        target_side = 1 if host.turn_signal == "left" else -1
        if lateral * target_side <= 0 or not 2.5 <= abs(lateral) <= 5.0:
            return None
        if -15.0 <= longitudinal <= 8.0:
            return max(0.0, abs(longitudinal) / max(host.speed_mps, 0.5))
        if not -35.0 < longitudinal < -15.0:
            return None
        other_speed_along = other.speed_mps * math.cos(
            self._heading_difference(host, other)
        )
        closing_speed = other_speed_along - host.speed_mps
        if closing_speed <= 5.0:
            return None
        ttc = -longitudinal / closing_speed
        if ttc > 3.0:
            return None
        return ttc

    def _wrong_way_ttc(
        self, host: VehicleState, other: VehicleState
    ) -> float | None:
        if (
            self._heading_difference(host, other) <= 2.6
            or min(host.speed_mps, other.speed_mps) <= 0.5
            or not self._same_lane_or_corridor(host, other)
        ):
            return None
        return self._approach_time(host, other) or 0.0

    def _stationary_hazard_ttc(
        self, host: VehicleState, other: VehicleState
    ) -> float | None:
        if (
            host.speed_mps <= 0.5
            or other.speed_mps >= 0.5
            or not (other.is_disabled or other.turn_signal == "hazard")
            or not self._same_lane_or_corridor(host, other)
        ):
            return None
        longitudinal, _ = self._relative_coordinates(host, other)
        if not 0 < longitudinal <= self.STATIONARY_HAZARD_RANGE_M:
            return None
        ttc = max(
            0.0,
            (longitudinal - self.VEHICLE_COLLISION_RADIUS_M) / host.speed_mps,
        )
        if ttc > max(
            self.STATIONARY_HAZARD_HORIZON_SECONDS,
            self.eebl_horizon_seconds,
        ):
            return None
        return ttc

    @staticmethod
    def _approach_time(
        first: VehicleState, second: VehicleState
    ) -> float | None:
        dx, dy = second.x - first.x, second.y - first.y
        distance = math.hypot(dx, dy)
        if distance <= 1e-9:
            return 0.0
        first_vx = first.speed_mps * math.cos(first.heading_rad)
        first_vy = first.speed_mps * math.sin(first.heading_rad)
        second_vx = second.speed_mps * math.cos(second.heading_rad)
        second_vy = second.speed_mps * math.sin(second.heading_rad)
        closing_speed = -(
            dx * (second_vx - first_vx) + dy * (second_vy - first_vy)
        ) / distance
        if closing_speed <= 0:
            return None
        return max(
            0.0,
            (distance - ThreatEngine.VEHICLE_COLLISION_RADIUS_M)
            / closing_speed,
        )

    def _collision_time(
        self, first: VehicleState, second: VehicleState
    ) -> float | None:
        first_vx = first.speed_mps * math.cos(first.heading_rad)
        first_vy = first.speed_mps * math.sin(first.heading_rad)
        second_vx = second.speed_mps * math.cos(second.heading_rad)
        second_vy = second.speed_mps * math.sin(second.heading_rad)
        rx, ry = second.x - first.x, second.y - first.y
        vx, vy = second_vx - first_vx, second_vy - first_vy
        radius = self.VEHICLE_COLLISION_RADIUS_M
        c = rx * rx + ry * ry - radius * radius
        if c <= 0:
            return 0.0
        a = vx * vx + vy * vy
        if a < 1e-9:
            return None
        b = 2.0 * (rx * vx + ry * vy)
        discriminant = b * b - 4.0 * a * c
        if discriminant < 0:
            return None
        collision_time = (-b - math.sqrt(discriminant)) / (2.0 * a)
        if collision_time < 0:
            return None
        return collision_time
