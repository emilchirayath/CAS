from app.models import VehicleState


CRUISING_SPEED_MPS = 26.0
INITIAL_GAP_M = 55.0
BRAKE_START_SECONDS = 0.5
EMERGENCY_DECELERATION_MPS2 = 8.0
ADJACENT_LANE_OFFSET_M = -3.6


def traffic_sudden_brake_traffic(elapsed_seconds: float) -> list[VehicleState]:
    elapsed = max(0.0, elapsed_seconds)
    braking_elapsed = max(0.0, elapsed - BRAKE_START_SECONDS)
    stopping_time = CRUISING_SPEED_MPS / EMERGENCY_DECELERATION_MPS2
    braking_distance_time = min(braking_elapsed, stopping_time)
    host_x = CRUISING_SPEED_MPS * elapsed
    lead_x = (
        INITIAL_GAP_M
        + host_x
        - 0.5 * EMERGENCY_DECELERATION_MPS2 * braking_distance_time**2
    )
    lead_speed = max(
        0.0, CRUISING_SPEED_MPS - EMERGENCY_DECELERATION_MPS2 * braking_elapsed
    )
    return [
        VehicleState("HOST", host_x, 0.0, CRUISING_SPEED_MPS, 0.0),
        VehicleState(
            "LEAD",
            lead_x,
            0.0,
            lead_speed,
            0.0,
            braking=braking_elapsed > 0.0 and lead_speed > 0.0,
        ),
        VehicleState(
            "ADJACENT",
            host_x + 12.0,
            ADJACENT_LANE_OFFSET_M,
            CRUISING_SPEED_MPS,
            0.0,
        ),
    ]
