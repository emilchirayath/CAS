from app.models import VehicleState


def stationary_hazard(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState("HOST", elapsed * 20.0, 0.0, 20.0, 0.0, lane_id=1),
        VehicleState(
            "DISABLED",
            150.0,
            0.0,
            0.0,
            0.0,
            turn_signal="hazard",
            lane_id=1,
            is_disabled=True,
        ),
    ]
