from app.models import VehicleState


def intersection_cross(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState("HOST", elapsed * 10.0, 0.0, 10.0, 0.0, lane_id=1),
        VehicleState(
            "CROSS",
            20.0,
            -20.0 + elapsed * 10.0,
            10.0,
            1.5707963267948966,
            lane_id=2,
        ),
    ]
