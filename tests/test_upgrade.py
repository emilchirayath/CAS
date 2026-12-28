import json
import math
import subprocess
import unittest
from dataclasses import replace
from fastapi.testclient import TestClient
from app.bench import Receiver, encode, sample, bench_app
from app.engine import V2VEngine
from app.main import create_app
from app.models import VehicleState,BSM


class Upgrades(unittest.TestCase):
    def test_signed_telemetry(self):
        key=bytes(range(32))
        rx=Receiver({"HOST":key})
        f=sample("HOST",1,100,0,12)
        f.update(yaw_dps=30,brake=True,accel_mps2=-3)
        self.assertTrue(rx.accept(encode(key,f),100))
        car=rx.current(100)[0]
        self.assertAlmostEqual(car.speed_mps,12)
        self.assertAlmostEqual(car.yaw_rate,math.pi/6)
        self.assertTrue(car.braking)
        self.assertEqual(car.acceleration_mps2,-3)
        self.assertFalse(rx.accept(encode(key,f),100))
        self.assertFalse(rx.accept(encode(bytes(32),dict(f,seq=2,time=101)),101))
        for change in [dict(id="unknown"),dict(lat=91),dict(accuracy_m=20),dict(time=90),
                       dict(time=105),dict(brake=1),dict(speed_kmh=-2),dict(lon=12)]:
            self.assertFalse(rx.accept(encode(key,{**f,"seq":2,"time":101,**change}),101))
        self.assertEqual(rx.current(101),[])
        self.assertTrue(rx.accept(encode(key,sample("HOST",2,101,12,12)),101))
        self.assertAlmostEqual(rx.current(101)[0].x,12,places=4)

    def test_udp_bench(self):
        app=bench_app({"HOST":bytes(32),"LEAD":bytes(range(32))},True,0)
        with TestClient(app) as client:
            self.assertEqual(client.post("/api/tick",json={}).status_code,404)
            with client.websocket_connect("/ws") as ws:
                for _ in range(12):
                    snap=ws.receive_json()
                    if len(snap["vehicles"])==2:
                        break
                self.assertEqual(len(snap["vehicles"]),2)
                self.assertIn("0 rejected",snap["bench"])

    def test_viewers_share_frames(self):
        with TestClient(create_app()) as client:
            with client.websocket_connect("/ws") as a,client.websocket_connect("/ws") as b:
                a.receive_json()
                b.receive_json()
                self.assertEqual(client.post("/api/tick",json={"timestamp":2,"vehicles":[]}).status_code,200)
                self.assertEqual(a.receive_json()["timestamp"],2)
                self.assertEqual(b.receive_json()["timestamp"],2)

    def test_arc(self):
        source="""const {pose}=require('./web_dashboard/safety.js');
        console.log(JSON.stringify(pose({x:0,y:0,heading_rad:0,yaw_rate:1,speed_mps:10,acceleration_mps2:0},1)))"""
        p=json.loads(subprocess.check_output(["node","-e",source]))
        self.assertAlmostEqual(p["x"],10*math.sin(1))
        self.assertAlmostEqual(p["y"],10*(1-math.cos(1)))

    def test_conditions_and_auth(self):
        e=V2VEngine()
        host=VehicleState("HOST",0,0,20,0)
        lead=VehicleState("LEAD",28,0,8,0,occluded=True)
        report=BSM(**lead.to_dict(),timestamp=0,sequence=1)
        before=e.threats.evaluate([host],{"HOST":[report]},0)[0]
        e.update_config(dict(decel_mps2=3,gps_error_m=.5,max_latency_seconds=.2,obstruction_loss=.3))
        after=e.threats.evaluate([host],{"HOST":[report]},0)[0]
        self.assertGreater(after.risk["stopping_distance_m"],before.risk["stopping_distance_m"])
        e.step([host,lead],0)
        self.assertEqual(e.radio.obstructed,2)
        msg=next(d.message for d in e._pending if d.sender_id=="LEAD")
        self.assertNotEqual(msg.x,lead.x)
        self.assertLessEqual(abs(msg.x-lead.x),.5)
        self.assertFalse(V2VEngine().security.verify("HOST",msg,0).accepted)
        with self.assertRaises(ValueError):
            e.update_config(dict(gps_error_m=50))

    def test_queue_warning_and_adjacent_lane(self):
        h=VehicleState("H",0,0,15,0)
        lead=VehicleState("L",29,0,15,0)
        brake=VehicleState("B",45,0,4,0,braking=True)
        for y in [0,3.6]:
            engine=V2VEngine()
            for t in [0,.2]:
                reports=[BSM(**v.to_dict(),timestamp=t,sequence=1) for v in [lead,replace(brake,y=y)]]
                alerts=engine.threats.evaluate([h],{"H":reports},t)
            self.assertEqual(any(a.alert_type=="QUEUE_BRAKING" for a in alerts),y==0)
