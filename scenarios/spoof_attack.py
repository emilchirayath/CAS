from app.models import BSM


def forged_ghost_braking_packet(timestamp: float) -> BSM:
    return BSM(
        vehicle_id="GHOST_BRAKER",
        timestamp=timestamp,
        sequence=1,
        x=35.0,
        y=0.0,
        speed_mps=0.0,
        heading_rad=0.0,
        braking=True,
        signature="not-a-valid-hmac",
    )
