from app.models import VehicleState


def do_not_pass(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    return [
        VehicleState(
            "HOST",
            elapsed * 20.0,
            0.0,
            20.0,
            0.0,
            turn_signal="right",
            lane_id=1,
        ),
        VehicleState(
            "TRUCK",
            35.0 + elapsed * 10.0,
            0.0,
            10.0,
            0.0,
            lane_id=1,
        ),
        VehicleState(
            "ONCOMING",
            160.0 - elapsed * 25.0,
            -3.6,
            25.0,
            3.141592653589793,
            lane_id=-1,
        ),
    ]
