# Cassie — Vehicle Safety Assistant

Cassie is a simulator-independent vehicle-to-vehicle (V2V) safety demonstration. It receives vehicle snapshots, models Basic Safety Message (BSM) broadcasts and radio effects, authenticates messages, evaluates collision hazards, and streams alerts to a lightweight web dashboard. SUMO and CARLA are optional external state providers; Cassie's core does not import either simulator.

## Architecture

```text
Input / Scenarios
        |
        v
BSM Broadcast & Radio Simulation
        |
        v
Per-Vehicle HMAC & Kinematic Security
        |
        v
Shared V2V trajectory and risk engine
        |
        v
Unique Alert Episodes
        |
        +------> Optional Observer ------> Rotating JSONL / CSV Logs
        |
        v
FastAPI / WebSocket API ------> Driver dashboard
```

The engine produces immutable snapshots. Presentation and HTTP serialization live at the API boundary, while disk logging is handled asynchronously through an optional observer.

## Requirements and setup

Use Python 3.10+ and install Node.js 20+ on PATH for the shared prediction engine. No npm packages are required. From PowerShell in the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt httpx
```

Start the live scenario/dashboard server:

```powershell
.\.venv\Scripts\python.exe -m app.main --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). The dashboard is self-contained and has no CDN dependencies. `/CAS.png` serves the Cassie logo. It prefers the live Python API and WebSocket; if those are unavailable (for example, on static hosting), it automatically runs the scenarios in a built-in browser simulation and keeps the map, warnings, metrics, spoof test, settings, and reports usable. Browser mode is a demonstration and does not replace the backend's authenticated message validation or live simulator data.

To run the standalone moving two-vehicle demo instead:

```powershell
.\.venv\Scripts\python.exe -m app.main --host 127.0.0.1 --port 8000 --mock
```

The mock mode streams braking and radio updates continuously. Scenario endpoints intentionally return HTTP 409 while mock mode is active; use the normal server command to launch the built-in scenarios.

## Driver display

Use the bottom-left menu to select a scenario or change **My vehicle**. The road and inset follow your selected car. Each feed holds up to four events. Driver alerts and rejected packets are local to the selected view. Packet loss and reports cover the session. Roads are schematic.

For shared scenarios open `/dashboard` and `/dashboard?role=LEAD` in separate tabs of the same server. For external feeds use `/dashboard?vehicle_id=CAR_01`. These are display filters, not access controls. Opening index.html directly starts a standalone simulation.

## Optional Gemini Live

The assistant is disabled by default. Set GEMINI_API_KEY in the server environment before starting, or use the voice launcher. The server speaks Gemini Live directly over WebSockets. CASSIE_MODEL can override gemini-live-1. Keep credentials out of the HTML and repository. See [voice setup](app/VOICE.md) for automatic warnings, quotas and private hosting.

Choose **Start Gemini Live** from the menu and grant microphone access once per session. Audio and simulation readings go to Google and may incur API charges. Talk hands-free. The four dots show listening and playback. Choose **End AI session** to disconnect. Visual alerts operate separately.

## Run scenarios and try the dashboard

On the dashboard, choose a scenario from the **Scenarios** menu. All scenarios stream vehicle states and alerts over `/ws` when the backend is available; browser mode runs the matching client-side scenarios. Traffic Sudden Brake demonstrates EEBL followed by a critical collision alert without flagging the adjacent-lane vehicle. The spoof scenario and **Inject Test Spoof** button exercise packet rejection and update the security feed and blocked-spoof counter.

The scenarios can also be started through:

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/blind_curve_brake
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/spoof_attack
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/traffic_sudden_brake
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/intersection_cross
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/turn_across_path
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/do_not_pass
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/blind_spot_merge
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/wrong_way_driver
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/scenario/stationary_hazard
```

Only one scenario can run at a time. Scenario vehicle IDs are unique per run to avoid old authenticated messages contaminating a later run.

**Demo** starts a manual drive from rest. W or Up accelerates, A/D or Left/Right steer, and S or Down brakes. Release and press the brake again at rest to reverse. Space brakes hard and R resets the vehicle. The menu pauses driving. Eight other drivers follow the town roads. Glancing contact slides along the curb. A direct hit gives a short rebound. Warnings reflect traffic and driver input. The nine scripted scenarios and spoof injection are separate from Demo. Stop Demo to return to the prior dashboard.

**Export Report** downloads JSON, and **Print Summary** opens a printable HTML session report.

## Connect CARLA/SUMO or another simulator

Run Cassie without `--mock`. The external simulator owns its own synchronized tick; after each synchronized tick, submit its vehicle states to `POST /api/tick`. Cassie's `BridgeTickAdapter` converts supported snapshots into `VehicleState` inputs and calls the engine once without advancing either simulator.

Example request:

```json
{
  "timestamp": 12.5,
  "vehicles": [
    {
      "vehicle_id": "CAR_01",
      "x": 10.0,
      "y": 2.5,
      "speed_mps": 12.0,
      "heading_rad": 0.0,
      "braking": false,
      "intersection_id": "J1",
      "occluded": false,
      "turn_signal": "none",
      "yaw_rate": 0.0,
      "lane_id": 1,
      "is_disabled": false
    }
  ]
}
```

`vehicle_id`, `x`, `y`, `speed_mps`, and `heading_rad` are required. Optional fields include `braking`, `intersection_id`, `occluded`, `turn_signal` (`none`, `left`, `right`, or `hazard`), `yaw_rate`, `lane_id`, and `is_disabled`. Convert external coordinates, speed units, and heading conventions at the simulator boundary: Cassie expects metres, metres/second, and radians. `occluded` is an explicit scene/map hint, not a simulator dependency. Do not put CARLA or SUMO imports in core modules.

## Modules

- `app/models.py` — Immutable vehicle, BSM, alert, security event, engine event, and engine snapshot data models.
- `app/v2v_radio_sim.py` — Range-aware packet delivery, packet loss and latency, adaptive cruising/braking broadcast rates, channel-capacity throttling, and airtime-based utilization.
- `app/bsm_security.py` — Canonical-message HMAC-SHA256 signing, per-vehicle key registration/derivation, timestamp and replay checks, and kinematic jump validation. The deterministic development key fallback is for demos/tests only; production deployments need securely provisioned per-vehicle keys.
- `app/threat_engine.py` sends verified reports to a local Node worker. The server and browser use `web_dashboard/safety.js` for prediction, hazard selection and warning state.
- `app/engine.py` — Simulator-independent tick orchestration: BSM broadcast/receive, security verification, threat evaluation, unique alert episode tracking, and immutable snapshots. It does not write logs or format HMI content.
- `app/metrics.py` — Observer-side JSONL and CSV logging with configurable size limits and bounded backups.
- `app/bridge_adapter.py` — Converts canonical external snapshot mappings or `VehicleState` values into engine ticks without simulator imports.
- `app/main.py` — FastAPI boundary, WebSocket dashboard updates, scenario endpoints, API serialization, live configuration, report generation, and asynchronous observer logging.
- `web_dashboard/index.html` — Offline-capable responsive dashboard with live map, alerts/security feed, four-dot assistant indicator, grouped action menu, settings drawer, and report links.
- `scenarios/` — Simulator-free braking, dense-traffic, intersection, turn-across-path, do-not-pass, blind-spot, wrong-way, stationary-hazard, and spoof demonstrations.

## API reference

| Method and route | Purpose |
| --- | --- |
| `GET /` | Serve the dashboard. |
| `GET /CAS.png` | Serve the Cassie logo. |
| `GET /api/health` | Basic health check. |
| `GET /api/state` | Return the latest serialized dashboard snapshot. |
| `POST /api/tick` | Accept `{ "timestamp": number, "vehicles": [...] }` from a synchronized bridge tick and return the resulting snapshot. |
| `POST /api/scenario/blind_curve_brake` | Start the blind-curve braking scenario; returns `202`. |
| `POST /api/scenario/spoof_attack` | Start the spoof scenario; returns `202`. |
| `POST /api/scenario/traffic_sudden_brake` | Start the multi-car sudden-braking scenario; returns `202`. |
| `POST /api/scenario/intersection_cross` | Start the IMA crossing-path scenario; returns `202`. |
| `POST /api/scenario/turn_across_path` | Start the LTA scenario; returns `202`. |
| `POST /api/scenario/do_not_pass` | Start the DNPW scenario; returns `202`. |
| `POST /api/scenario/blind_spot_merge` | Start the blind-spot/lane-change scenario; returns `202`. |
| `POST /api/scenario/wrong_way_driver` | Start the wrong-way scenario; returns `202`. |
| `POST /api/scenario/stationary_hazard` | Start the disabled-vehicle hazard scenario; returns `202`. |
| `POST /api/inject-spoof` | Inject the dashboard's unsigned test packet; the response indicates acceptance and rejection reason. |
| `GET /api/config` | Read current TTC, packet-drop, range, and channel-capacity settings. |
| `POST /api/config` | Validate and atomically update any provided configuration fields; returns the full updated configuration. |
| `GET /api/report` | Download a JSON session report. |
| `GET /api/report?format=html` | Open a printable HTML session report. |
| `WS /ws` | Receive the latest snapshot on connect and each subsequent live update. |

Configuration JSON fields are `critical_ttc_seconds`, `warning_ttc_seconds`, `packet_drop_rate` (0 inclusive to 1 exclusive), `comm_range_m`, and `channel_capacity_hz`. TTC thresholds must be non-negative and the warning threshold cannot be below the critical threshold. Range and channel capacity must be positive. Unknown fields and invalid values return HTTP 422.

The JSON and printable reports include session tick count, current active alerts, unique alert episodes, average warning lead time, spoof blocks, average channel utilization, and recent security events.

## Tests

Run the standard-library test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

If `pytest` is installed in the environment, the same tests can also be run with:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Predictive safety simulation

The dashboard needs safety.js next to index.html. The standalone demo includes a copy.
The simulator only tracks connected peers with a recent V2V report. No V2V data is an unknown state. The browser simulates packet delivery, while the Python server also verifies BSM signatures. All senders and receivers must use the same updated signed message schema.

Optional vehicle fields include length_m and width_m (default 4 and 1.8), acceleration_mps2, road_id, lane_heading_rad (permitted direction) and integer level. Heading is travel direction in radians. Set reversing to indicate backward travel. The town flag selects the demo's 80 m street grid with left-hand traffic. External scenarios should omit it. No road map is inferred from GPS. Road ID filtering assumes different parallel roads are separated unless a common intersection is supplied.

The policy predicts oriented footprint overlap with short, bounded yaw and acceleration extrapolation. Confidence describes packet age only. Braking margin and required deceleration are estimates, not calibrated collision probabilities. Older consumers should consult risk.hit for predicted contact. Legacy ttc_seconds may describe headway, crossing time or a manoeuvre window instead.

Demo auto-brake is off by default and acts only on the player's simulated forward movement. No control output goes to a physical vehicle. Critical audio cues require browser audio permission and a user gesture. Gemini is optional and separate from decision making.

Use ?seed=5 to repeat radio draws for the same browser tick inputs. Export Report includes up to 200 recent warning transitions, including vehicle positions and input history. Keep reports private. Run `node app/replay.js report.json` in this directory to re-evaluate each transition. This checks reproducibility, not real-world accuracy. Use controlled simulation only.
