from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Settings
from .models import ProbeResult, StreamHealth


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class HealthStateStore:
    """Git-friendly JSON state store tracking stream health, EWMA latency, and circuit breaker."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.records: dict[str, StreamHealth] = {}

    def load(self) -> None:
        if not self.path.exists():
            self.records = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            self.records = {}
            return
        items = raw.get("streams", {}) if isinstance(raw, dict) else {}
        self.records = {
            url: StreamHealth.from_dict(data)
            for url, data in items.items()
            if isinstance(data, dict)
        }

    def save(self, now: datetime | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": format_iso(now or utc_now()),
            "streams": {url: self.records[url].to_dict() for url in sorted(self.records)},
        }
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def is_in_cooldown(self, url: str, now: datetime) -> bool:
        rec = self.records.get(url)
        if rec is None or not rec.cooldown_until:
            return False
        until = parse_iso(rec.cooldown_until)
        if until is None:
            return False
        return now < until

    def mark_seen(self, urls: set[str], now: datetime) -> None:
        now_str = format_iso(now)
        for url in urls:
            rec = self.records.get(url)
            if rec is None:
                self.records[url] = StreamHealth(url=url, last_seen_at=now_str)
            else:
                rec.last_seen_at = now_str

    def record_probe(self, result: ProbeResult, settings: Settings, now: datetime) -> StreamHealth:
        now_str = format_iso(now)
        rec = self.records.get(result.url)
        if rec is None:
            rec = StreamHealth(url=result.url, last_seen_at=now_str)
            self.records[result.url] = rec

        rec.total_checks += 1
        rec.last_checked_at = now_str
        rec.last_seen_at = now_str

        if result.ok:
            rec.success_count += 1
            rec.consecutive_failures = 0
            rec.last_ok_at = now_str
            rec.cooldown_until = ""
            rec.last_error = ""
            if rec.ewma_latency_ms <= 0:
                rec.ewma_latency_ms = result.latency_ms
            else:
                rec.ewma_latency_ms = 0.4 * result.latency_ms + 0.6 * rec.ewma_latency_ms
        else:
            rec.consecutive_failures += 1
            rec.last_error = result.error
            if rec.consecutive_failures >= settings.circuit_breaker_failures:
                cooldown_until = now + timedelta(hours=settings.cooldown_hours)
                rec.cooldown_until = format_iso(cooldown_until)

        return rec

    def prune_stale(self, stale_days: int, now: datetime) -> int:
        cutoff = now - timedelta(days=stale_days)
        removed = 0
        for url in list(self.records.keys()):
            rec = self.records[url]
            last_seen = parse_iso(rec.last_seen_at) or parse_iso(rec.last_checked_at)
            if last_seen is not None and last_seen < cutoff:
                del self.records[url]
                removed += 1
        return removed
