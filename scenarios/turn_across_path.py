from app.models import VehicleState


def turn_across_path(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState(
            "TURNING",
            elapsed * 12.0,
            0.0,
            12.0,
            0.0,
            intersection_id="TURN_JUNCTION",
            occluded=True,
            turn_signal="right",
            yaw_rate=-0.2,
            lane_id=1,
        ),
        VehicleState(
            "BLOCKING_TRUCK",
            42.0 + elapsed * 12.0,
            0.0,
            12.0,
            0.0,
            lane_id=1,
        ),
        VehicleState(
            "ONCOMING",
            100.0 - elapsed * 15.0,
            -3.6,
            15.0,
            3.141592653589793,
            lane_id=-1,
        ),
    ]
