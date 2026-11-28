from app.models import VehicleState


def blind_curve_braking_pair(timestamp: float) -> list[VehicleState]:
    lead_x = 90.0 + max(0.0, timestamp - 3.0) * 20.0
    lead_speed = max(0.0, 22.0 - max(0.0, min(timestamp - 3.0, 3.5)) * 7.5)
    return [
        VehicleState("HOST", timestamp * 24.0, 0.0, 24.0, 0.0, occluded=True),
        VehicleState(
            "LEAD",
            lead_x,
            0.0,
            lead_speed,
            0.0,
            braking=3.0 <= timestamp <= 6.5,
            occluded=True,
        ),
    ]
