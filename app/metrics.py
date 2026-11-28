from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from .models import Alert, EngineEvent, SecurityEvent


class MetricsLogger:
    def __init__(
        self,
        output_dir: str | Path = "logs",
        max_bytes: int = 1_048_576,
        backup_count: int = 3,
    ) -> None:
        if max_bytes <= 0 or backup_count < 0:
            raise ValueError("max_bytes must be positive and backup_count non-negative")
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = self.output_dir / "events.jsonl"
        self.metrics_path = self.output_dir / "metrics.csv"
        self.max_bytes = max_bytes
        self.backup_count = backup_count
        self._warning_lead_time_total = 0.0
        self._warning_lead_time_samples = 0
        self.alert_count = 0
        self.spoofed_packets_blocked = 0

    def observe(self, event: EngineEvent) -> None:
        if event.event_type == "tick":
            if event.snapshot is None:
                raise ValueError("Tick event must include a snapshot")
            for alert in event.snapshot.new_alerts:
                self.record_alert(alert)
            self.record_tick(
                event.timestamp,
                dict(event.snapshot.radio_stats),
                active_alerts=len(event.snapshot.active_alerts),
                unique_alerts=event.snapshot.unique_alerts,
            )
        elif event.event_type == "spoof_blocked":
            if event.security_event is None:
                raise ValueError("Spoof event must include security details")
            self.record_spoof_blocked(event.security_event)
        else:
            raise ValueError(f"Unknown engine event type: {event.event_type}")

    def record_alert(self, alert: Alert) -> None:
        self.alert_count += 1
        self._warning_lead_time_total += alert.ttc_seconds
        self._warning_lead_time_samples += 1
        self._write_event({"type": "alert", **alert.to_dict()})

    def record_spoof_blocked(self, event: SecurityEvent) -> None:
        self.spoofed_packets_blocked += 1
        self._write_event(
            {
                "type": "spoof_blocked",
                "timestamp": event.timestamp,
                "receiver_id": event.receiver_id,
                "vehicle_id": event.vehicle_id,
                "reason": event.reason,
            }
        )

    def record_tick(
        self,
        timestamp: float,
        radio_stats: dict[str, Any],
        active_alerts: int,
        unique_alerts: int,
    ) -> None:
        row = {
            "timestamp": timestamp,
            "packets_sent": radio_stats["packets_sent"],
            "packets_dropped": radio_stats["packets_dropped"],
            "packet_drop_rate": radio_stats["packet_drop_rate"],
            "channel_utilization": radio_stats["channel_utilization"],
            "active_alerts": active_alerts,
            "unique_alerts": unique_alerts,
            "spoofed_packets_blocked": self.spoofed_packets_blocked,
            "warning_lead_time_seconds": self.summary()[
                "warning_lead_time_seconds"
            ],
        }
        fields = list(row)
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writerow(row)
        row_bytes = output.getvalue().encode("utf-8")
        is_new_file = (
            not self.metrics_path.exists() or self.metrics_path.stat().st_size == 0
        )
        if not is_new_file:
            is_new_file = self._rotate_if_needed(self.metrics_path, len(row_bytes))
        if is_new_file:
            output = io.StringIO(newline="")
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerow(row)
            row_bytes = output.getvalue().encode("utf-8")
        with self.metrics_path.open("ab") as output_file:
            output_file.write(row_bytes)

    def summary(self) -> dict[str, Any]:
        return {
            "alerts": self.alert_count,
            "unique_alerts": self.alert_count,
            "spoofed_packets_blocked": self.spoofed_packets_blocked,
            "warning_lead_time_seconds": (
                self._warning_lead_time_total / self._warning_lead_time_samples
                if self._warning_lead_time_samples
                else None
            ),
        }

    def _write_event(self, event: dict[str, Any]) -> None:
        line = (json.dumps(event, separators=(",", ":")) + "\n").encode("utf-8")
        self._rotate_if_needed(self.events_path, len(line))
        with self.events_path.open("ab") as output:
            output.write(line)

    def _rotate_if_needed(self, path: Path, incoming_bytes: int) -> bool:
        if not path.exists():
            return False
        current_size = path.stat().st_size
        if current_size and current_size + incoming_bytes > self.max_bytes:
            self._rotate(path)
            return True
        return False

    def _rotate(self, path: Path) -> None:
        if self.backup_count == 0:
            if path.exists():
                path.unlink()
            return
        oldest = path.with_name(f"{path.name}.{self.backup_count}")
        if oldest.exists():
            oldest.unlink()
        for index in range(self.backup_count, 0, -1):
            source = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
            destination = path.with_name(f"{path.name}.{index}")
            if source.exists():
                source.replace(destination)
