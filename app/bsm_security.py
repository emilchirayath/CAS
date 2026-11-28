from __future__ import annotations

import hashlib
import hmac
import json
import math
from dataclasses import dataclass

from .models import BSM, VehicleState


@dataclass(frozen=True)
class VerificationResult:
    accepted: bool
    reason: str


class BSMSecurity:
    def __init__(
        self,
        key: bytes,
        max_age_seconds: float = 1.5,
        max_future_skew_seconds: float = 0.1,
        max_speed_mps: float = 70.0,
        max_acceleration_mps2: float = 15.0,
    ) -> None:
        if not key:
            raise ValueError("Development key-derivation secret must not be empty")
        for name, value in (
            ("max_age_seconds", max_age_seconds),
            ("max_future_skew_seconds", max_future_skew_seconds),
            ("max_speed_mps", max_speed_mps),
            ("max_acceleration_mps2", max_acceleration_mps2),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        self._derivation_secret = key
        self._vehicle_keys: dict[str, bytes] = {}
        self.max_age_seconds = max_age_seconds
        self.max_future_skew_seconds = max_future_skew_seconds
        self.max_speed_mps = max_speed_mps
        self.max_acceleration_mps2 = max_acceleration_mps2
        self._last_messages: dict[tuple[str, str], BSM] = {}
        self.rejected: dict[str, int] = {}

    def register_vehicle_key(self, vehicle_id: str, key: bytes) -> None:
        if not vehicle_id:
            raise ValueError("vehicle_id must not be empty")
        if not key:
            raise ValueError("Vehicle HMAC key must not be empty")
        self._vehicle_keys[vehicle_id] = bytes(key)

    def _key_for_vehicle(self, vehicle_id: str) -> bytes:
        registered_key = self._vehicle_keys.get(vehicle_id)
        if registered_key is not None:
            return registered_key
        return hmac.new(
            self._derivation_secret,
            b"v2v-development-vehicle-key:" + vehicle_id.encode("utf-8"),
            hashlib.sha256,
        ).digest()

    def sign(self, message: BSM) -> BSM:
        canonical = json.dumps(
            message.unsigned_dict(), sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        signature = hmac.new(
            self._key_for_vehicle(message.vehicle_id), canonical, hashlib.sha256
        ).hexdigest()
        return BSM(**message.unsigned_dict(), signature=signature)

    def verify(
        self, receiver_id: str, message: BSM, now: float
    ) -> VerificationResult:
        if not math.isfinite(now):
            return self._reject("invalid_timestamp")
        expected = self.sign(BSM(**message.unsigned_dict())).signature
        if not hmac.compare_digest(expected, message.signature):
            return self._reject("invalid_signature")
        age = now - message.timestamp
        if age > self.max_age_seconds:
            return self._reject("stale_timestamp")
        if age < -self.max_future_skew_seconds:
            return self._reject("future_timestamp")
        if message.speed_mps < 0 or message.speed_mps > self.max_speed_mps:
            return self._reject("impossible_speed")

        key = (receiver_id, message.vehicle_id)
        previous = self._last_messages.get(key)
        if previous is not None:
            elapsed = message.timestamp - previous.timestamp
            if elapsed <= 0 or message.sequence <= previous.sequence:
                return self._reject("replayed_or_out_of_order")
            distance = math.hypot(message.x - previous.x, message.y - previous.y)
            if distance > self.max_speed_mps * elapsed + 5.0:
                return self._reject("impossible_position_jump")
            if (
                abs(message.speed_mps - previous.speed_mps)
                > self.max_acceleration_mps2 * elapsed + 4.0
            ):
                return self._reject("impossible_speed_jump")

        self._last_messages[key] = message
        return VerificationResult(True, "accepted")

    def _reject(self, reason: str) -> VerificationResult:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1
        return VerificationResult(False, reason)
