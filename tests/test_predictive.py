"""Deterministic V2V policy regressions. No browser or network required."""
import math
import unittest
from dataclasses import replace

from app.models import VehicleState, BSM
from app.threat_engine import ThreatEngine
from app.engine import V2VEngine


class PredictiveTests(unittest.TestCase):
    def setUp(self):
        self.engine = ThreatEngine()
        self.host = VehicleState("H", 0, 0, 15, 0)
        self.car = VehicleState("C", 20, 0, 5, 0, braking=True)

    def check(self, *cars, now=1., age=0.):
        messages = [BSM(**v.to_dict(), timestamp=now-age, sequence=1) for v in cars]
        return self.engine.evaluate([self.host], {"H": messages}, now)

    def test_lost_radio_never_uses_ground_truth_for_peer(self):
        self.assertEqual(self.engine.evaluate([self.host, self.car], {}, 1), [])

    def test_geometry_is_transmitted_and_used(self):
        engine = V2VEngine()
        engine.radio.base_packet_loss = engine.radio.max_latency_seconds = 0
        truck = replace(self.car, length_m=12)
        alert = engine.step([self.host, truck], 0).active_alerts[0]
        self.assertAlmostEqual(alert.risk["hit"], 1.2)

    def test_separate_levels_and_parallel_roads(self):
        self.host = replace(self.host, level=1, road_id="A")
        self.assertFalse(self.check(replace(self.car, level=2)))
        self.assertFalse(self.check(replace(self.car, road_id="B")))

    def test_receding_and_stale(self):
        self.assertFalse(self.check(self.car, age=1.01))
        self.assertFalse(self.check(self.car, age=-.01))
        self.assertFalse(self.check(replace(self.car, speed_mps=24)))

    def test_sufficient_braking_prevents_conflict(self):
        self.host = replace(self.host, acceleration_mps2=-9, braking=True)
        self.assertFalse(self.check(replace(self.car, x=35)))

    def test_width_and_lateral_motion(self):
        self.assertFalse(self.check(replace(self.car, x=8, y=2.1)))
        self.assertTrue(self.check(replace(self.car, x=8, y=2.1, width_m=2.8)))

    def test_cut_in(self):
        other = replace(self.car, x=16, y=3.5, speed_mps=10, heading_rad=-.16)
        self.assertEqual(self.check(other)[0].alert_type, "CUT_IN")

    def test_headway_confirmation_hysteresis_and_clearance(self):
        car = replace(self.car, speed_mps=15, braking=False)
        self.assertFalse(self.check(car))
        first = self.check(car, now=1.2)[0]
        self.assertEqual(first.alert_type, "SHORT_HEADWAY")
        self.assertEqual(self.check(replace(car,x=24), now=1.3)[0].alert_id, first.alert_id)
        self.assertFalse(self.check(replace(car,x=30), now=1.4))
        self.assertEqual(self.engine.incidents[-1]["state"], "cleared")

    def test_priority_and_deduplication(self):
        urgent = replace(self.car, vehicle_id="U", x=12)
        result = self.check(self.car, urgent, urgent)
        self.assertEqual([a.other_vehicle_id for a in result], ["U", "C"])
        self.assertEqual(result[0].severity,"critical")

    def test_host_and_remote_wrong_way_are_distinct(self):
        self.host = replace(self.host,x=10,y=-1.85,town=True)
        legal = replace(self.car,x=60,y=-1.85,town=True,heading_rad=math.pi,braking=False)
        self.check(legal)
        alerts = self.check(legal,now=1.7)
        self.assertIn("HOST_WRONG_WAY",[a.alert_type for a in alerts])
        self.assertNotIn("WRONG_WAY_DRIVER",[a.alert_type for a in alerts])

    def test_radio_age_advances_position_before_assessment(self):
        self.assertAlmostEqual(self.check(self.car,age=.4)[0].risk["gap_m"],18)

    def test_dimensions_are_validated(self):
        for bad in (0, -3, math.inf, math.nan):
            with self.assertRaises(ValueError):
                replace(self.car,length_m=bad)

    def test_preset_identifies_which_driver_is_wrong(self):
        from scenarios.wrong_way_driver import wrong_way_driver
        engine = V2VEngine()
        engine.radio.base_packet_loss = engine.radio.max_latency_seconds = 0
        engine.step(wrong_way_driver(0), 0)
        alerts = engine.step(wrong_way_driver(.7), .7).active_alerts
        self.assertEqual({a.vehicle_id:a.alert_type for a in alerts},
                         {"HOST":"WRONG_WAY_DRIVER","WRONG_WAY":"HOST_WRONG_WAY"})
