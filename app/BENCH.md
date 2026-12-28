# CAS sensor bench

This prototype displays observations only. It has no vehicle control interface. Profiles describe synthetic conditions and have not been calibrated on a real road.

## Run the two-node bench

Choose mode 3 in CAS-Upgrade.cmd or run `python -m app.bench` in the CAS directory. Open http://127.0.0.1:8010/ in two tabs. Select Host in one and Lead in the other. Both tabs receive the same stream and maintain separate views. Check that the badge says Synthetic with two current nodes. Use Trip & nearby cars to review and save each view before closing the tab.

The synthetic mode runs in memory if local UDP is unavailable. Its badge identifies the transport. Only the UDP mode tests datagram delivery.

## Bring a receiver online

Use an isolated desk setup. Each node needs a GNSS fix, an aligned IMU, a read-only speed source and a brake-state input. A receiver can forward signed messages over a USB serial link or through a local UDP relay. The bridge accepts the format below, not raw CAN, GNSS sentences or proprietary radio frames.

1. Generate separate random 32-byte keys for each node. Store a JSON object mapping IDs such as HOST and LEAD to 64 hexadecimal digits each in a private file outside the project. Provision only the corresponding key on each sender. The sample uses throwaway keys.
2. Stop the synthetic bench. Run `python -m app.bench --keys C:\private\nodes.json` for the loopback UDP receiver on port 9123. For a serial receiver, install pyserial in the same environment and append `--serial COM5`, replacing COM5 with the actual port. The serial connection uses 115200 baud and newline framing.
3. Use app.bench.encode on a sender or implement its packet format. Prefix the exact UTF-8 JSON bytes with the lowercase hexadecimal HMAC-SHA256 over those bytes and a single space. Send one frame per UDP datagram or serial line. Do not include the line ending in the signature.
4. Each sample needs id, increasing integer seq, Unix time in seconds under time, lat and lon in degrees, accuracy_m, speed_kmh, course_deg clockwise from true north, yaw_dps positive left, accel_mps2 positive forward and a boolean brake. Use synchronized clocks. Frames must be within 750 ms of receipt and no more than 100 ms ahead. The bench rejects fixes with reported error over 5 m. That filter does not establish lane accuracy.
5. Inspect the badge for rejection counts. The first accepted fix sets the origin of a local flat map with a 2 km radius. Devices disappear after 750 ms without an accepted sample. The engine resamples the most recent positions at approximately 10 Hz and feeds them through the simulator. The resulting radio metrics are simulated.

## Validation log

Record the build, device IDs, clock offset, mounting orientation, fix accuracy and independent reference measurements. Keep keys out of reports.

| Check | Evidence to collect |
|---|---|
| Static pair | Compare displayed separation and side with measured positions. Repeat after swapping nodes. |
| Motion inputs | With a bench fixture, compare yaw sign, speed and brake transitions against the source log. |
| Dropout | Disconnect one test node. Record disappearance time and check that stale warnings clear. |
| Authentication | Submit a duplicate and a sample with the wrong test key. Check rejection counts and unchanged state. |
| Radio | Measure real send and receive timestamps and loss at known distances, with and without obstructions. Keep these separate from simulated metrics. |
| Review | Compare every alert against independent labels. Record misses, false alarms, lead time and side errors by scenario. |

Physical installation, node firmware, radio pairing, calibration and controlled field validation remain hardware-specific. Keep the prototype off public roads and do not use it for driving decisions.
