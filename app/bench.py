"""Read-only sensor bench. Never connects to vehicle control systems."""
import argparse
import asyncio
import hashlib
import hmac
import json
import math
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from .main import create_app, serialize_snapshot
from .models import VehicleState


def encode(key, sample):
    raw = json.dumps(sample, separators=(",", ":"), allow_nan=False).encode()
    return hmac.new(key, raw, hashlib.sha256).hexdigest().encode() + b" " + raw


class Receiver:
    def __init__(self, keys):
        if not 1 <= len(keys) <= 32 or len(set(keys.values())) != len(keys):
            raise ValueError("Use a distinct key per sender")
        for name, key in keys.items():
            if not re.fullmatch("[A-Za-z0-9_-]{1,40}", name) or len(key) != 32:
                raise ValueError("Expected a device ID and 32-byte key")
        self.keys = keys
        self.origin = None
        self.frames = {}
        self.rejected = 0

    def accept(self, packet, now):
        try:
            if len(packet) > 2048:
                raise ValueError()
            tag, raw = packet.rstrip(b"\r\n").split(b" ", 1)
            f = json.loads(raw)
            name = f["id"]
            key = self.keys[name]
            if not hmac.compare_digest(tag, hmac.new(key, raw, hashlib.sha256).hexdigest().encode()):
                raise ValueError()
            def number(field, low, high):
                value = f[field]
                if type(value) not in (float,int) or not low <= value <= high:
                    raise ValueError()
                return value
            stamp = number("time", now-.75, now+.1)
            seq = number("seq", 0, 2**53-1)
            lat, lon = number("lat",-85,85), number("lon",-180,180)
            number("accuracy_m", 0, 5)
            speed = number("speed_kmh",0,252)/3.6
            heading = math.radians(90-number("course_deg",0,360))
            yaw = math.radians(number("yaw_dps",-85,85))
            accel = number("accel_mps2",-12,6)
            if type(f["brake"]) is not bool or type(seq) is not int:
                raise ValueError()
            origin = self.origin or (lat,lon)
            x = math.radians(lon-origin[1])*6371000*math.cos(math.radians(origin[0]))
            y = math.radians(lat-origin[0])*6371000
            if math.hypot(x,y)>2000:
                raise ValueError()
            old = self.frames.get(name)
            if old:
                dt = stamp-old[0]
                if dt<=0 or seq<=old[1] or math.hypot(x-old[2].x,y-old[2].y)>70*dt+5:
                    raise ValueError()
            state = VehicleState(name,x,y,speed,heading,braking=f["brake"],
                                 acceleration_mps2=accel,yaw_rate=yaw)
            self.origin = origin
            self.frames[name] = (stamp,seq,state)
            return True
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            self.rejected += 1
            return False

    def current(self, now):
        return [state for stamp,_,state in self.frames.values() if -.1<=now-stamp<=.75]


class Input(asyncio.DatagramProtocol):
    def __init__(self, receiver):
        self.receiver = receiver

    def datagram_received(self, data, addr):
        self.receiver.accept(data,time.time())


def sample(name, sequence, stamp, x, speed):
    return dict(id=name,seq=sequence,time=stamp,lat=10.,lon=76.+math.degrees(x/(6371000*math.cos(math.radians(10)))),
                speed_kmh=speed*3.6,course_deg=90,yaw_dps=0,accel_mps2=0,brake=False,accuracy_m=.3)


def bench_app(keys, demo=False, port=9123, device=None):
    app=create_app()
    # No simulation writer, public proxy or voice session in this process.
    app.router.routes[:]=[route for route in app.router.routes
                          if getattr(route,"path","")!="/ws/assistant" and
                          "POST" not in (getattr(route,"methods",None) or set())]
    original=app.router.lifespan_context
    receiver=Receiver(keys)
    dashboard=app.state.dashboard
    engine=app.state.v2v_engine
    engine.radio.base_packet_loss=engine.radio.max_latency_seconds=0

    @asynccontextmanager
    async def lifespan(application):
        async with original(application):
            loop=asyncio.get_running_loop()
            transport=None
            if not device:
                try:
                    transport, _ = await loop.create_datagram_endpoint(
                        lambda:Input(receiver),local_addr=("127.0.0.1",port))
                except OSError:
                    if not demo:
                        raise
                    print("UDP unavailable. Running synthetic samples in memory.")
            if transport:
                target=transport.get_extra_info("sockname")
            start=loop.time()
            async def read_serial():
                while True:
                    line=await asyncio.to_thread(device.read_until,b"\n",2049)
                    if line:
                        receiver.accept(line,time.time())
            async def pump():
                seq=0
                while True:
                    elapsed=loop.time()-start
                    now=time.time()
                    if demo:
                        # Two signed simulated nodes. Smooth varying gap, no teleporting.
                        for name,x,speed in [("HOST",12*elapsed,12),
                                ("LEAD",12*elapsed+23+13*math.sin(.45*elapsed),12+5.85*math.cos(.45*elapsed))]:
                            packet=encode(keys[name],sample(name,seq,now,x,speed))
                            if transport:
                                transport.sendto(packet,target)
                            else:
                                receiver.accept(packet,now)
                    cars=receiver.current(now)
                    snap=serialize_snapshot(engine.step(cars,elapsed))
                    mode=("Synthetic UDP" if transport else "Synthetic in memory") if demo else ("Serial" if device else "Sensor UDP")
                    snap["bench"]=f"{mode} · {len(cars)} current · {receiver.rejected} rejected"
                    await dashboard.publish(snap)
                    seq+=1
                    await asyncio.sleep(.1)
            jobs=[asyncio.create_task(pump())]
            if device:
                jobs.append(asyncio.create_task(read_serial()))
            try:
                yield
            finally:
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs,return_exceptions=True)
                if transport:
                    transport.close()
    app.router.lifespan_context=lifespan
    return app


def main():
    import os
    import uvicorn
    os.environ.pop("GEMINI_API_KEY",None)
    os.environ.pop("CAS_PUBLIC_ORIGIN",None)
    parser=argparse.ArgumentParser()
    parser.add_argument("--keys",type=Path)
    parser.add_argument("--serial")
    args=parser.parse_args()
    if args.serial and not args.keys:
        parser.error("Provide a private device key file with --keys")
    device=None
    if args.keys:
        keys={k:bytes.fromhex(v) for k,v in json.loads(args.keys.read_text()).items()}
        if args.serial:
            import serial
            device=serial.Serial(args.serial,115200,timeout=.5)
    else:
        keys={name:secrets.token_bytes(32) for name in ("HOST","LEAD")}
    try:
        uvicorn.run(bench_app(keys,not args.keys,device=device), host="127.0.0.1",port=8010)
    finally:
        if device:
            device.close()


if __name__=="__main__":
    main()
