from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class UpstreamSource:
    """Configuration for a single upstream IPTV playlist source."""

    name: str
    url: str
    format: str = "auto"  # "auto" | "m3u" | "txt"
    enabled: bool = True
    priority: int = 100
    default_group: str = ""
    skip_probe: bool = False
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ChannelEntry:
    """A parsed channel stream entry from an upstream playlist."""

    raw_name: str
    name: str
    group: str
    url: str
    source_name: str
    tvg_id: str = ""
    tvg_name: str = ""
    tvg_logo: str = ""
    source_priority: int = 100
    skip_probe: bool = False


@dataclass
class ProbeResult:
    """Result of probing a single stream URL."""

    url: str
    ok: bool
    latency_ms: float = 0.0
    status_code: int = 0
    stream_type: str = ""  # "hls" | "direct" | "unknown"
    error: str = ""
    bytes_read: int = 0


@dataclass
class StreamHealth:
    """Persisted health state for a stream URL across scheduled runs."""

    url: str
    total_checks: int = 0
    success_count: int = 0
    consecutive_failures: int = 0
    ewma_latency_ms: float = 0.0
    last_checked_at: str = ""
    last_ok_at: str = ""
    last_seen_at: str = ""
    cooldown_until: str = ""
    last_error: str = ""

    @property
    def success_rate(self) -> float:
        if self.total_checks <= 0:
            return 0.0
        return self.success_count / self.total_checks

    def score(self) -> float:
        """Compute a 0..100 health score combining reliability and latency."""
        if self.total_checks == 0:
            return 0.0
        reliability = self.success_rate * 70.0
        # Latency score: 0ms -> 30, 5000ms+ -> 0
        latency = max(0.0, self.ewma_latency_ms)
        latency_score = max(0.0, 30.0 * (1.0 - min(latency, 5000.0) / 5000.0))
        penalty = min(40.0, self.consecutive_failures * 15.0)
        return round(max(0.0, reliability + latency_score - penalty), 2)

    def to_dict(self) -> dict[str, object]:
        return {
            "url": self.url,
            "total_checks": self.total_checks,
            "success_count": self.success_count,
            "consecutive_failures": self.consecutive_failures,
            "ewma_latency_ms": round(self.ewma_latency_ms, 1),
            "last_checked_at": self.last_checked_at,
            "last_ok_at": self.last_ok_at,
            "last_seen_at": self.last_seen_at,
            "cooldown_until": self.cooldown_until,
            "last_error": self.last_error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> StreamHealth:
        return cls(
            url=str(data.get("url", "")),
            total_checks=int(data.get("total_checks", 0)),
            success_count=int(data.get("success_count", 0)),
            consecutive_failures=int(data.get("consecutive_failures", 0)),
            ewma_latency_ms=float(data.get("ewma_latency_ms", 0.0)),
            last_checked_at=str(data.get("last_checked_at", "")),
            last_ok_at=str(data.get("last_ok_at", "")),
            last_seen_at=str(data.get("last_seen_at", "")),
            cooldown_until=str(data.get("cooldown_until", "")),
            last_error=str(data.get("last_error", "")),
        )


@dataclass
class RankedStream:
    """A verified stream ready to be written into output playlists."""

    entry: ChannelEntry
    latency_ms: float
    score: float
    stream_type: str = ""
    is_ipv6: bool = False


@dataclass
class UpstreamStat:
    """Fetch & parse statistics for one upstream source."""

    name: str
    url: str
    ok: bool
    parsed_count: int = 0
    error: str = ""


@dataclass
class RunSummary:
    """High-level summary of a full aggregation & probing run."""

    generated_at: str
    upstream_total: int
    upstream_ok: int
    raw_entries: int
    unique_urls: int
    probed_urls: int
    skipped_cooldown: int
    healthy_urls: int
    ipv6_passthrough_urls: int
    output_channels: int
    output_streams: int
    published: bool
    abort_reason: Optional[str] = None
    group_counts: dict[str, int] = field(default_factory=dict)
    upstream_stats: list[UpstreamStat] = field(default_factory=list)
