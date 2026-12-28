from app.models import VehicleState


def wrong_way_driver(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState("HOST", elapsed * 20.0, 0.0, 20.0, 0.0, lane_id=1, lane_heading_rad=0.0),
        VehicleState(
            "WRONG_WAY",
            180.0 - elapsed * 20.0,
            0.0,
            20.0,
            3.141592653589793,
            lane_id=1, lane_heading_rad=0.0,
        ),
    ]
