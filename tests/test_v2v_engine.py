import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.bsm_security import BSMSecurity
from app.engine import V2VEngine
from app.metrics import MetricsLogger
from app.main import create_app
from app.models import Alert, BSM, EngineEvent, SecurityEvent, VehicleState
from app.threat_engine import ThreatEngine
from app.v2v_radio_sim import V2VRadioSim


class SecurityTests(unittest.TestCase):
    def test_optional_v2v_fields_round_trip_and_are_signed(self) -> None:
        state = VehicleState(
            "CAR",
            1.0,
            2.0,
            10.0,
            0.2,
            turn_signal="left",
            yaw_rate=0.2,
            lane_id=-1,
            is_disabled=True,
        )
        self.assertEqual(VehicleState.from_dict(state.to_dict()), state)
        defaults = VehicleState.from_dict(
            {"vehicle_id": "OLD", "x": 0, "y": 0, "speed_mps": 0, "heading_rad": 0}
        )
        self.assertEqual(defaults.turn_signal, "none")
        self.assertEqual(defaults.lane_id, None)

        security = BSMSecurity(b"test-key")
        message = security.sign(
            BSM(
                "CAR",
                1.0,
                1,
                1.0,
                2.0,
                10.0,
                0.2,
                False,
                turn_signal="left",
                yaw_rate=0.2,
                lane_id=-1,
                is_disabled=True,
            )
        )
        restored = BSM.from_dict(message.to_dict())
        self.assertTrue(security.verify("HOST", restored, 1.0).accepted)
        self.assertEqual(restored.as_vehicle_state().turn_signal, "left")
        tampered = BSM.from_dict({**message.to_dict(), "lane_id": 1})
        self.assertEqual(
            security.verify("HOST", tampered, 1.0).reason, "invalid_signature"
        )

    def test_optional_v2v_fields_are_validated(self) -> None:
        with self.assertRaisesRegex(ValueError, "turn_signal"):
            VehicleState("CAR", 0, 0, 0, 0, turn_signal="straight")
        with self.assertRaisesRegex(ValueError, "yaw_rate"):
            VehicleState("CAR", 0, 0, 0, 0, yaw_rate=float("nan"))
        with self.assertRaisesRegex(TypeError, "lane_id"):
            VehicleState("CAR", 0, 0, 0, 0, lane_id=True)

    def test_signed_message_is_accepted_and_tampering_is_rejected(self) -> None:
        security = BSMSecurity(b"test-key")
        message = security.sign(BSM("CAR", 1.0, 1, 0, 0, 10, 0, False))
        self.assertTrue(security.verify("HOST", message, 1.1).accepted)
        tampered = BSM(
            message.vehicle_id,
            message.timestamp + 0.1,
            2,
            message.x,
            message.y,
            message.speed_mps,
            message.heading_rad,
            True,
            signature=message.signature,
        )
        self.assertEqual(
            security.verify("HOST", tampered, 1.1).reason, "invalid_signature"
        )

    def test_vehicle_key_derivation_and_registration(self) -> None:
        sender = BSMSecurity(b"dev-root")
        verifier = BSMSecurity(b"dev-root")
        message = sender.sign(BSM("CAR", 1.0, 1, 0, 0, 10, 0, False))
        self.assertTrue(verifier.verify("HOST", message, 1.0).accepted)

        verifier.register_vehicle_key("CAR", b"registered-key")
        self.assertEqual(
            verifier.verify("OTHER", message, 1.1).reason, "invalid_signature"
        )
        sender.register_vehicle_key("CAR", b"registered-key")
        registered = sender.sign(BSM("CAR", 2.0, 2, 1, 0, 10, 0, False))
        self.assertTrue(verifier.verify("HOST", registered, 2.0).accepted)

    def test_stale_and_future_timestamps_are_rejected(self) -> None:
        security = BSMSecurity(b"test-key")
        stale = security.sign(BSM("CAR", 0.0, 1, 0, 0, 10, 0, False))
        future = security.sign(BSM("FUTURE", 1.0, 1, 0, 0, 10, 0, False))
        self.assertEqual(security.verify("HOST", stale, 2.0).reason, "stale_timestamp")
        self.assertEqual(
            security.verify("HOST", future, 0.8).reason, "future_timestamp"
        )
        self.assertEqual(
            security.verify("HOST", future, float("nan")).reason,
            "invalid_timestamp",
        )

    def test_impossible_position_and_speed_jumps_are_rejected(self) -> None:
        security = BSMSecurity(b"test-key")
        first = security.sign(BSM("CAR", 1.0, 1, 0, 0, 5, 0, False))
        position_jump = security.sign(BSM("CAR", 1.1, 2, 100, 0, 5, 0, False))
        self.assertTrue(security.verify("HOST", first, 1.0).accepted)
        self.assertEqual(
            security.verify("HOST", position_jump, 1.1).reason,
            "impossible_position_jump",
        )

        speed_security = BSMSecurity(b"another-key")
        initial = speed_security.sign(BSM("CAR", 1.0, 1, 0, 0, 5, 0, False))
        speed_jump = speed_security.sign(BSM("CAR", 1.1, 2, 0, 0, 30, 0, False))
        self.assertTrue(speed_security.verify("HOST", initial, 1.0).accepted)
        self.assertEqual(
            speed_security.verify("HOST", speed_jump, 1.1).reason,
            "impossible_speed_jump",
        )

    def test_invalid_key_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BSMSecurity(b"test-key", max_age_seconds=float("inf"))
        with self.assertRaises(ValueError):
            BSMSecurity(b"test-key").register_vehicle_key("CAR", b"")


class ThreatTests(unittest.TestCase):
    def test_critical_collision_precedes_eebl(self) -> None:
        host = VehicleState("HOST", 0, 0, 10, 0)
        lead = VehicleState("LEAD", 30, 0, 10, 3.141592653589793, braking=True)
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(lead)]}, now=1.0
        )
        self.assertEqual(alerts[0].alert_type, "COLLISION_WARNING")
        self.assertEqual(alerts[0].severity, "critical")
        self.assertAlmostEqual(alerts[0].ttc_seconds, 1.3, places=1)

    def test_eebl_is_reported_at_longer_range(self) -> None:
        host = VehicleState("HOST", 0, 0, 20, 0)
        lead = VehicleState("LEAD", 50, 0, 10, 0, braking=True)
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(lead)]}, now=1.0
        )
        self.assertEqual(alerts[0].alert_type, "EEBL")
        self.assertGreater(alerts[0].ttc_seconds, 3.0)

    def test_parallel_adjacent_lane_is_not_a_collision_corridor(self) -> None:
        host = VehicleState("HOST", 0, 0, 20, 0)
        adjacent = VehicleState("ADJACENT", 30, 3.5, 10, 0)
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(adjacent)]}, now=1.0
        )
        self.assertEqual(alerts, [])

    def test_occlusion_and_intersection_warnings_are_preserved(self) -> None:
        occluded_host = VehicleState(
            "HOST", 0, 0, 10, 0, intersection_id="J1", occluded=True, lane_id=1
        )
        approaching = VehicleState(
            "REMOTE", 50, 0, 10, 3.141592653589793, intersection_id="J1", lane_id=-1
        )
        occlusion = ThreatEngine().evaluate(
            [occluded_host], {"HOST": [self._as_bsm(approaching)]}, now=1.0
        )
        self.assertEqual(occlusion[0].alert_type, "BLIND_CURVE_WARNING")

        crossing_host = VehicleState("JUNCTION_HOST", 0, 0, 10, 0, intersection_id="J1")
        crossing = VehicleState(
            "CROSSING",
            20,
            -20,
            10,
            1.5707963267948966,
            intersection_id="J1",
        )
        intersection = ThreatEngine().evaluate(
            [crossing_host], {"JUNCTION_HOST": [self._as_bsm(crossing)]}, now=1.0
        )
        self.assertEqual(intersection[0].alert_type, "INTERSECTION_WARNING")

    def test_occlusion_does_not_bypass_the_prediction_horizon(self) -> None:
        host = VehicleState(
            "HOST", 0, 0, 10, 0, intersection_id="J1", occluded=True, lane_id=1
        )
        remote = VehicleState(
            "REMOTE", 100, 0, 10, 3.141592653589793, intersection_id="J1", lane_id=-1
        )
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(remote)]}, now=1.0
        )
        self.assertEqual(alerts, [])

    def test_ttc_horizon_is_inclusive(self) -> None:
        host = VehicleState("HOST", 0, 0, 10, 0)
        remote = VehicleState("REMOTE", 64, 0, 10, 3.141592653589793)
        alert = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(remote)]}, now=1.0
        )
        self.assertEqual(len(alert), 1)
        self.assertAlmostEqual(alert[0].ttc_seconds, 3.0)

    def test_intersection_movement_assist_and_clearance_negative_case(self) -> None:
        host = VehicleState("HOST", 0, 0, 10, 0, lane_id=1)
        conflict = VehicleState(
            "CROSS", 20, -20, 10, 1.5707963267948966, lane_id=2
        )
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(conflict)]}, now=1.0
        )
        ima = next(alert for alert in alerts if alert.alert_type == "INTERSECTION_CONFLICT")
        self.assertEqual(ima.hazard_type, "intersection_conflict")
        self.assertEqual(ima.message, "Intersection conflict")
        self.assertAlmostEqual(ima.ttc_seconds, 2.0)

        clears_later = VehicleState(
            "CROSS", 20, -50, 10, 1.5707963267948966, lane_id=2
        )
        self.assertEqual(
            ThreatEngine().evaluate(
                [host], {"HOST": [self._as_bsm(clears_later)]}, now=1.0
            ),
            [],
        )

    def test_turn_across_path_requires_turn_intent_and_oncoming_approach(self) -> None:
        turning = VehicleState(
            "TURNING", 0, 0, 12, 0, turn_signal="left", lane_id=1
        )
        oncoming = VehicleState(
            "ONCOMING", 80, 3.6, 15, 3.141592653589793, lane_id=-1
        )
        alerts = ThreatEngine().evaluate(
            [turning], {"TURNING": [self._as_bsm(oncoming)]}, now=1.0
        )
        alert = next(alert for alert in alerts if alert.alert_type == "TURN_ACROSS_PATH")
        self.assertEqual(alert.hazard_type, "turn_across_path")
        self.assertEqual(alert.message, "Turn across path")

        no_signal = VehicleState("TURNING", 0, 0, 12, 0, lane_id=1)
        self.assertEqual(
            ThreatEngine().evaluate(
                [no_signal], {"TURNING": [self._as_bsm(oncoming)]}, now=1.0
            ),
            [],
        )

    def test_do_not_pass_requires_overtake_intent_slow_lead_and_oncoming_traffic(
        self,
    ) -> None:
        host = VehicleState(
            "HOST", 0, 0, 20, 0, turn_signal="left", lane_id=1
        )
        truck = VehicleState("TRUCK", 35, 0, 10, 0, lane_id=1)
        oncoming = VehicleState(
            "ONCOMING", 130, 3.6, 25, 3.141592653589793, lane_id=-1
        )
        alerts = ThreatEngine().evaluate(
            [host],
            {"HOST": [self._as_bsm(truck), self._as_bsm(oncoming)]},
            now=1.0,
        )
        warning = next(alert for alert in alerts if alert.alert_type == "DO_NOT_PASS")
        self.assertEqual(warning.hazard_type, "do_not_pass")

        no_overtake_signal = VehicleState("HOST", 0, 0, 20, 0, lane_id=1)
        negative = ThreatEngine().evaluate(
            [no_overtake_signal],
            {"HOST": [self._as_bsm(truck), self._as_bsm(oncoming)]},
            now=1.0,
        )
        self.assertNotIn("DO_NOT_PASS", [alert.alert_type for alert in negative])

    def test_blind_spot_lane_change_requires_signal_and_adjacent_occupant(self) -> None:
        host = VehicleState(
            "HOST", 0, 0, 18, 0, turn_signal="left", lane_id=1
        )
        closing = VehicleState("CLOSING", -20, 3.6, 26, 0, lane_id=2)
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(closing)]}, now=1.0
        )
        alert = next(
            alert
            for alert in alerts
            if alert.alert_type == "BLIND_SPOT_LANE_CHANGE"
        )
        self.assertEqual(alert.hazard_type, "blind_spot_lane_change")

        not_closing = VehicleState("CLOSING", -20, 3.6, 19, 0, lane_id=2)
        self.assertEqual(
            ThreatEngine().evaluate(
                [host], {"HOST": [self._as_bsm(not_closing)]}, now=1.0
            ),
            [],
        )

    def test_wrong_way_requires_a_live_head_on_approach(self) -> None:
        for x, y, heading in [(-30, 0, 0), (60, 3.7, 0.06), (0, 0, 0)]:
            with self.subTest(x=x, y=y):
                host = VehicleState("HOST", 0, 0, 10, heading)
                other = VehicleState("OTHER", x, y, 10, 3.141592653589793)
                alerts = ThreatEngine().evaluate(
                    [host], {"HOST": [self._as_bsm(other)]}, now=1.0
                )
                self.assertFalse(any(a.alert_type == "WRONG_WAY_DRIVER" for a in alerts))

    def test_wrong_way_is_critical_but_adjacent_opposing_lane_is_ignored(self) -> None:
        host = VehicleState("HOST", 0, 0, 20, 0, lane_id=1)
        wrong_way = VehicleState(
            "WRONG", 120, 0, 20, 3.141592653589793, lane_id=1
        )
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(wrong_way)]}, now=1.0
        )
        warning = next(
            alert for alert in alerts if alert.alert_type == "WRONG_WAY_DRIVER"
        )
        self.assertEqual(warning.severity, "critical")
        self.assertEqual(warning.hazard_type, "wrong_way_driver")

        legal_oncoming = VehicleState(
            "LEGAL",
            30,
            3.6,
            20,
            3.141592653589793,
            lane_id=-1,
        )
        self.assertEqual(
            ThreatEngine().evaluate(
                [host], {"HOST": [self._as_bsm(legal_oncoming)]}, now=1.0
            ),
            [],
        )

    def test_stationary_hazard_extended_range_and_negative_case(self) -> None:
        host = VehicleState("HOST", 0, 0, 20, 0, lane_id=1)
        disabled = VehicleState(
            "DISABLED",
            150,
            0,
            0,
            0,
            turn_signal="hazard",
            lane_id=1,
            is_disabled=True,
        )
        alerts = ThreatEngine().evaluate(
            [host], {"HOST": [self._as_bsm(disabled)]}, now=1.0
        )
        warning = next(
            alert for alert in alerts if alert.alert_type == "STATIONARY_HAZARD"
        )
        self.assertGreater(warning.ttc_seconds, ThreatEngine().prediction_horizon_seconds)
        self.assertEqual(warning.hazard_type, "stationary_hazard")

        ordinary_stop = VehicleState("STOPPED", 150, 0, 0, 0, lane_id=1)
        self.assertEqual(
            ThreatEngine().evaluate(
                [host], {"HOST": [self._as_bsm(ordinary_stop)]}, now=1.0
            ),
            [],
        )

    @staticmethod
    def _as_bsm(vehicle: VehicleState) -> BSM:
        return BSM(
            vehicle.vehicle_id,
            1.0,
            1,
            vehicle.x,
            vehicle.y,
            vehicle.speed_mps,
            vehicle.heading_rad,
            vehicle.braking,
            vehicle.intersection_id,
            vehicle.occluded,
            turn_signal=vehicle.turn_signal,
            yaw_rate=vehicle.yaw_rate,
            lane_id=vehicle.lane_id,
            is_disabled=vehicle.is_disabled,
        )


class EngineTests(unittest.TestCase):
    @staticmethod
    def _following_pair() -> list[VehicleState]:
        return [
            VehicleState("HOST", 0, 0, 20, 0),
            VehicleState("LEAD", 35, 0, 10, 0, braking=True),
        ]

    def test_snapshots_are_immutable_and_contain_active_and_unique_alerts(self) -> None:
        observed: list[EngineEvent] = []
        engine = V2VEngine(observer=observed.append)
        engine.radio.base_packet_loss = 0.0
        engine.radio.max_latency_seconds = 0.0

        first = engine.step(self._following_pair(), 0.0)
        second = engine.step(self._following_pair(), 0.1)
        third = engine.step(self._following_pair(), 0.2)
        self.assertTrue(first.active_alerts)
        self.assertGreater(first.unique_alerts, 0)
        self.assertEqual(second.unique_alerts, first.unique_alerts)
        self.assertEqual(third.unique_alerts, first.unique_alerts)
        self.assertEqual(second.new_alerts, ())
        self.assertTrue(all(event.event_type == "tick" for event in observed))
        self.assertIsInstance(first.vehicles, tuple)
        with self.assertRaises((AttributeError, TypeError)):
            first.timestamp = 99

    def test_ended_alert_episode_counts_again_when_it_restarts(self) -> None:
        engine = V2VEngine()
        engine.radio.base_packet_loss = 0.0
        engine.radio.max_latency_seconds = 0.0
        first = engine.step(self._following_pair(), 0.0)
        engine.step([], 0.1)
        restarted = engine.step(self._following_pair(), 0.2)
        self.assertGreater(first.unique_alerts, 0)
        self.assertEqual(
            restarted.unique_alerts,
            first.unique_alerts + len(restarted.new_alerts),
        )
        self.assertEqual(len(restarted.new_alerts), first.unique_alerts)

    def test_spoof_rejection_is_observed_and_counted(self) -> None:
        observed: list[EngineEvent] = []
        engine = V2VEngine(observer=observed.append)
        forged = BSM("GHOST", 1.0, 1, 35, 7, 0, 0, True)
        result = engine.inject_spoof("HOST", forged, 1.0)
        snapshot = engine.snapshot()
        self.assertFalse(result["accepted"])
        self.assertEqual(snapshot.spoofed_packets_blocked, 1)
        self.assertEqual(snapshot.security_events[0].reason, "invalid_signature")
        self.assertEqual(snapshot.security_events[0].to_dict()["x"], 35)
        self.assertEqual(snapshot.security_events[0].to_dict()["y"], 7)
        self.assertEqual(observed[0].event_type, "spoof_blocked")

    def test_optional_bsm_fields_reach_the_threat_engine(self) -> None:
        engine = V2VEngine()
        engine.radio.base_packet_loss = 0.0
        engine.radio.max_latency_seconds = 0.0
        first_tick = [
            VehicleState("HOST", 0, 0, 18, 0, turn_signal="left", lane_id=1),
            VehicleState("PEER", -20, 3.6, 26, 0, lane_id=2),
        ]
        second_tick = [
            VehicleState("HOST", 9, 0, 18, 0, turn_signal="left", lane_id=1),
            VehicleState("PEER", -11, 3.6, 26, 0, lane_id=2),
        ]
        engine.step(first_tick, 0.0)
        snapshot = engine.step(second_tick, 0.5)
        self.assertIn(
            "BLIND_SPOT_LANE_CHANGE",
            [alert.alert_type for alert in snapshot.active_alerts],
        )

    def test_non_finite_and_non_monotonic_ticks_are_rejected(self) -> None:
        engine = V2VEngine()
        with self.assertRaisesRegex(ValueError, "finite"):
            engine.step([], float("nan"))
        engine.step([], 1.0)
        with self.assertRaisesRegex(ValueError, "monotonic"):
            engine.step([], 0.9)

    def test_engine_without_observer_does_not_create_logs(self) -> None:
        engine = V2VEngine()
        engine.step([], 0.0)
        self.assertFalse(hasattr(engine, "metrics"))
        self.assertFalse(hasattr(engine, "hmi"))


class RadioTests(unittest.TestCase):
    def test_normal_and_braking_broadcast_rates(self) -> None:
        radio = V2VRadioSim(seed=1)
        cruising = VehicleState("CRUISE", 0, 0, 10, 0)
        braking = VehicleState("BRAKE", 0, 0, 10, 0, braking=True)
        self.assertTrue(radio.broadcast_due(cruising, 0.0))
        self.assertFalse(radio.broadcast_due(cruising, 0.49))
        self.assertTrue(radio.broadcast_due(cruising, 0.5))
        self.assertTrue(radio.broadcast_due(braking, 0.0))
        self.assertFalse(radio.broadcast_due(braking, 0.05))
        self.assertTrue(radio.broadcast_due(braking, 0.1))
        self.assertEqual(radio.effective_broadcast_rates["CRUISE"], 2.0)
        self.assertEqual(radio.effective_broadcast_rates["BRAKE"], 10.0)
        radio.retain_active_vehicles({"BRAKE"})
        self.assertNotIn("CRUISE", radio.effective_broadcast_rates)

    def test_congestion_throttles_rates_and_reports_airtime_utilization(self) -> None:
        radio = V2VRadioSim(
            congestion_limit_hz=3.0,
            packet_airtime_seconds=0.01,
            base_packet_loss=0.0,
        )
        first = VehicleState("A", 0, 0, 10, 0)
        second = VehicleState("B", 1, 0, 10, 0)
        self.assertTrue(radio.broadcast_due(first, 0))
        self.assertTrue(radio.broadcast_due(second, 0))
        self.assertAlmostEqual(radio.effective_broadcast_rates["A"], 1.5)
        self.assertAlmostEqual(radio.effective_broadcast_rates["B"], 1.5)
        self.assertAlmostEqual(radio.stats()["aggregate_broadcast_rate_hz"], 3.0)
        self.assertAlmostEqual(radio.stats()["channel_utilization"], 0.03)
        radio.retain_active_vehicles({"A"})
        self.assertAlmostEqual(radio.effective_broadcast_rates["A"], 2.0)

    def test_rate_reduction_delays_next_broadcast(self) -> None:
        radio = V2VRadioSim(congestion_limit_hz=4.0)
        cruising = VehicleState("CRUISE", 0, 0, 10, 0)
        braking = VehicleState("BRAKE", 1, 0, 10, 0, braking=True)
        self.assertTrue(radio.broadcast_due(cruising, 0.0))
        self.assertTrue(radio.broadcast_due(braking, 0.05))
        self.assertFalse(radio.broadcast_due(cruising, 0.5))

    def test_out_of_range_and_dropped_packets_are_counted(self) -> None:
        radio = V2VRadioSim(
            comm_range_m=100.0,
            base_packet_loss=0.99,
            max_latency_seconds=0.0,
            seed=1,
        )
        sender = VehicleState("SENDER", 0, 0, 10, 0)
        nearby = VehicleState("NEAR", 10, 0, 10, 0)
        far = VehicleState("FAR", 101, 0, 10, 0)
        message = BSM("SENDER", 1.0, 1, 0, 0, 10, 0, False)
        deliveries = radio.create_deliveries(message, sender, [nearby, far], 1.0)
        self.assertEqual(len(deliveries), 1)
        self.assertTrue(deliveries[0].dropped)
        self.assertEqual(deliveries[0].delivery_time, 1.0)
        self.assertEqual(radio.stats()["packets_out_of_range"], 1)
        self.assertEqual(radio.stats()["packets_dropped"], 1)

    def test_invalid_radio_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            V2VRadioSim(max_latency_seconds=-0.1)
        with self.assertRaises(ValueError):
            V2VRadioSim(congestion_limit_hz=0)


class MetricsTests(unittest.TestCase):
    def test_logs_rotate_with_bounded_backups_and_csv_headers(self) -> None:
        with tempfile.TemporaryDirectory() as output_dir:
            logger = MetricsLogger(output_dir, max_bytes=200, backup_count=2)
            for tick in range(8):
                logger.record_spoof_blocked(
                    SecurityEvent(
                        float(tick), "HOST", "GHOST", False, "invalid_signature"
                    )
                )
                logger.record_tick(
                    float(tick),
                    {
                        "packets_sent": tick,
                        "packets_dropped": 0,
                        "packet_drop_rate": 0.0,
                        "channel_utilization": 0.1,
                    },
                    active_alerts=1,
                    unique_alerts=tick,
                )
            event_logs = list(Path(output_dir).glob("events.jsonl*"))
            metric_logs = list(Path(output_dir).glob("metrics.csv*"))
            self.assertLessEqual(len(event_logs), 3)
            self.assertLessEqual(len(metric_logs), 3)
            self.assertTrue(Path(output_dir, "events.jsonl.1").exists())
            self.assertTrue(Path(output_dir, "metrics.csv.1").exists())
            self.assertTrue(
                Path(output_dir, "metrics.csv")
                .read_text(encoding="utf-8")
                .startswith("timestamp,")
            )

    def test_observer_logs_only_new_alert_events_and_tick_rows(self) -> None:
        with tempfile.TemporaryDirectory() as output_dir:
            logger = MetricsLogger(output_dir)
            alert = Alert("a1", 1.0, "A", "B", "EEBL", "high", 4.0, "braking")
            snapshot = replace(
                V2VEngine().snapshot(),
                new_alerts=(alert,),
                unique_alerts=1,
            )
            tick_event = EngineEvent("tick", 1.0, snapshot=snapshot)
            logger.observe(tick_event)
            self.assertTrue(Path(output_dir, "metrics.csv").exists())
            self.assertEqual(logger.summary()["unique_alerts"], 1)


class ApiTests(unittest.TestCase):
    def test_all_scenario_endpoints_accept_requests(self) -> None:
        scenario_names = (
            "blind_curve_brake",
            "traffic_sudden_brake",
            "spoof_attack",
            "intersection_cross",
            "turn_across_path",
            "do_not_pass",
            "blind_spot_merge",
            "wrong_way_driver",
            "stationary_hazard",
        )
        for scenario_name in scenario_names:
            with self.subTest(scenario=scenario_name):
                engine = V2VEngine()
                with tempfile.TemporaryDirectory() as output_dir:
                    metrics = MetricsLogger(output_dir)
                    with patch("app.main.MetricsLogger", return_value=metrics):
                        with TestClient(create_app(engine)) as client:
                            response = client.post(
                                f"/api/scenario/{scenario_name}"
                            )
                            self.assertEqual(response.status_code, 202)
                            self.assertEqual(
                                response.json()["scenario"], scenario_name
                            )

    def test_new_scenarios_stream_their_expected_hazards(self) -> None:
        scenarios = {
            "intersection_cross": "INTERSECTION_CONFLICT",
            "turn_across_path": "TURN_ACROSS_PATH",
            "do_not_pass": "DO_NOT_PASS",
            "blind_spot_merge": "BLIND_SPOT_LANE_CHANGE",
            "wrong_way_driver": "WRONG_WAY_DRIVER",
            "stationary_hazard": "STATIONARY_HAZARD",
        }
        for scenario_name, expected_alert in scenarios.items():
            with self.subTest(scenario=scenario_name):
                engine = V2VEngine()
                engine.radio.base_packet_loss = 0.0
                engine.radio.max_latency_seconds = 0.0
                with tempfile.TemporaryDirectory() as output_dir:
                    metrics = MetricsLogger(output_dir)
                    with patch("app.main.MetricsLogger", return_value=metrics):
                        with TestClient(create_app(engine)) as client:
                            with client.websocket_connect("/ws") as websocket:
                                websocket.receive_json()
                                response = client.post(
                                    f"/api/scenario/{scenario_name}"
                                )
                                self.assertEqual(response.status_code, 202)
                                seen_alerts: set[str] = set()
                                for _ in range(30):
                                    update = websocket.receive_json()
                                    seen_alerts.update(
                                        alert["alert_type"]
                                        for alert in update["new_alerts"]
                                    )
                                    if expected_alert in seen_alerts:
                                        break
                                self.assertIn(expected_alert, seen_alerts)

    def test_tick_endpoint_round_trips_optional_vehicle_fields(self) -> None:
        with tempfile.TemporaryDirectory() as output_dir:
            metrics = MetricsLogger(output_dir)
            with patch("app.main.MetricsLogger", return_value=metrics):
                with TestClient(create_app(V2VEngine())) as client:
                    response = client.post(
                        "/api/tick",
                        json={
                            "timestamp": 0.0,
                            "vehicles": [
                                {
                                    "vehicle_id": "CAR",
                                    "x": 0,
                                    "y": 0,
                                    "speed_mps": 10,
                                    "heading_rad": 0,
                                    "turn_signal": "right",
                                    "yaw_rate": -0.2,
                                    "lane_id": -2,
                                    "is_disabled": False,
                                }
                            ],
                        },
                    )
        self.assertEqual(response.status_code, 200)
        vehicle = response.json()["vehicles"][0]
        self.assertEqual(vehicle["turn_signal"], "right")
        self.assertEqual(vehicle["yaw_rate"], -0.2)
        self.assertEqual(vehicle["lane_id"], -2)
        self.assertFalse(vehicle["is_disabled"])

    def test_spoof_endpoint_preserves_ghost_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as output_dir:
            metrics = MetricsLogger(output_dir)
            with patch("app.main.MetricsLogger", return_value=metrics):
                with TestClient(create_app(V2VEngine())) as client:
                    response = client.post(
                        "/api/inject-spoof",
                        json={"vehicle_id": "GHOST", "x": 35, "y": 12},
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertFalse(response.json()["accepted"])
                    event = client.get("/api/state").json()["security_events"][0]
        self.assertEqual(event["x"], 35)
        self.assertEqual(event["y"], 12)

    def test_traffic_sudden_brake_streams_eebl_then_critical_without_adjacent_alerts(
        self,
    ) -> None:
        engine = V2VEngine()
        engine.radio.base_packet_loss = 0.0
        engine.radio.max_latency_seconds = 0.0
        with tempfile.TemporaryDirectory() as output_dir:
            metrics = MetricsLogger(output_dir)
            with patch("app.main.MetricsLogger", return_value=metrics):
                with TestClient(create_app(engine)) as client:
                    with client.websocket_connect("/ws") as websocket:
                        initial = websocket.receive_json()
                        self.assertEqual(initial["total_ticks"], 0)
                        response = client.post(
                            "/api/scenario/traffic_sudden_brake"
                        )
                        self.assertEqual(response.status_code, 202)
                        self.assertEqual(
                            response.json()["scenario"], "traffic_sudden_brake"
                        )

                        alert_order: list[str] = []
                        saw_braking_lead = False
                        critical_alerts: list[dict[str, object]] = []
                        adjacent_id = ""
                        for _ in range(75):
                            update = websocket.receive_json()
                            self.assertGreater(
                                update["total_ticks"], initial["total_ticks"]
                            )
                            vehicles = update["vehicles"]
                            self.assertEqual(len(vehicles), 3)
                            adjacent_vehicles = [
                                vehicle
                                for vehicle in vehicles
                                if vehicle["vehicle_id"].endswith("_ADJACENT")
                            ]
                            self.assertEqual(len(adjacent_vehicles), 1)
                            adjacent_id = adjacent_vehicles[0]["vehicle_id"]
                            saw_braking_lead = saw_braking_lead or any(
                                vehicle["vehicle_id"].endswith("_LEAD")
                                and vehicle["braking"]
                                for vehicle in vehicles
                            )
                            for alert in update["new_alerts"]:
                                alert_type = alert["alert_type"]
                                if alert_type not in alert_order:
                                    alert_order.append(alert_type)
                            for alert in update["alerts"]:
                                self.assertNotIn(
                                    adjacent_id,
                                    {
                                        alert["vehicle_id"],
                                        alert["other_vehicle_id"],
                                    },
                                )
                                if alert["alert_type"] == "COLLISION_WARNING":
                                    critical_alerts.append(alert)
                            if (
                                "EEBL" in alert_order
                                and "COLLISION_WARNING" in alert_order
                            ):
                                break

                        self.assertTrue(saw_braking_lead)
                        self.assertIn("EEBL", alert_order)
                        self.assertIn("COLLISION_WARNING", alert_order)
                        self.assertLess(
                            alert_order.index("EEBL"),
                            alert_order.index("COLLISION_WARNING"),
                        )
                        self.assertTrue(
                            any(
                                alert["severity"] == "critical"
                                for alert in critical_alerts
                            )
                        )

    def test_config_endpoint_updates_runtime_and_rejects_invalid_thresholds(self) -> None:
        engine = V2VEngine()
        with tempfile.TemporaryDirectory() as output_dir:
            metrics = MetricsLogger(output_dir)
            with patch("app.main.MetricsLogger", return_value=metrics):
                with TestClient(create_app(engine)) as client:
                    original = client.get("/api/config").json()
                    self.assertEqual(original["critical_ttc_seconds"], 1.5)
                    updated = client.post(
                        "/api/config",
                        json={
                            "critical_ttc_seconds": 2.0,
                            "warning_ttc_seconds": 4.0,
                            "packet_drop_rate": 0.05,
                            "comm_range_m": 250,
                            "channel_capacity_hz": 180,
                        },
                    )
                    self.assertEqual(updated.status_code, 200)
                    self.assertEqual(updated.json()["warning_ttc_seconds"], 4.0)
                    self.assertEqual(engine.config(), updated.json())

                    invalid = client.post(
                        "/api/config",
                        json={
                            "critical_ttc_seconds": 3.0,
                            "warning_ttc_seconds": 2.0,
                        },
                    )
                    self.assertEqual(invalid.status_code, 422)
                    self.assertEqual(client.get("/api/config").json(), updated.json())

    def test_report_endpoint_includes_session_metrics_and_printable_html(self) -> None:
        engine = V2VEngine()
        with tempfile.TemporaryDirectory() as output_dir:
            metrics = MetricsLogger(output_dir)
            with patch("app.main.MetricsLogger", return_value=metrics):
                with TestClient(create_app(engine)) as client:
                    tick = client.post(
                        "/api/tick", json={"timestamp": 0.0, "vehicles": []}
                    )
                    self.assertEqual(tick.status_code, 200)
                    spoof = client.post("/api/inject-spoof", json={})
                    self.assertEqual(spoof.status_code, 200)
                    self.assertFalse(spoof.json()["accepted"])

                    report_response = client.get("/api/report")
                    self.assertEqual(report_response.status_code, 200)
                    report = report_response.json()
                    self.assertEqual(report["summary"]["total_ticks"], 1)
                    self.assertEqual(report["summary"]["active_alerts"], 0)
                    self.assertEqual(report["summary"]["active_alert_episodes"], 0)
                    self.assertEqual(report["summary"]["unique_alert_episodes"], 0)
                    self.assertEqual(report["summary"]["spoofs_blocked"], 1)
                    self.assertEqual(
                        report["recent_security_events"][0]["reason"],
                        "invalid_signature",
                    )

                    printable = client.get("/api/report?format=html")
                    self.assertEqual(printable.status_code, 200)
                    self.assertIn("Cassie", printable.text)
                    self.assertIn("Print report", printable.text)
                    self.assertEqual(
                        client.get("/api/report?format=markdown").status_code, 422
                    )


if __name__ == "__main__":
    unittest.main()
