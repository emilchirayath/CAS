from app.models import VehicleState


def blind_spot_merge(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState(
            "HOST",
            elapsed * 18.0,
            0.0,
            18.0,
            0.0,
            turn_signal="right",
            lane_id=1,
        ),
        VehicleState(
            "BLIND_SPOT",
            -24.0 + elapsed * 25.0,
            -3.6,
            25.0,
            0.0,
            lane_id=2,
        ),
    ]
