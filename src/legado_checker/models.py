from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class LegadoUpstream:
    """Upstream Legado book-source JSON subscription."""

    name: str
    url: str
    enabled: bool = True
    priority: int = 100
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class BookSourceEntry:
    """Normalized wrapper around a raw Legado book source dict."""

    canonical_url: str
    name: str
    group: str
    raw: dict[str, Any]
    source_name: str
    source_priority: int = 100


@dataclass
class RankedBookSource:
    """A verified book source ready to be emitted to Legado JSON."""

    entry: BookSourceEntry
    latency_ms: float
    score: float
    probe_level: str = "L1"  # "L1" | "L2"


@dataclass
class LegadoUpstreamStat:
    name: str
    url: str
    ok: bool
    raw_count: int = 0
    kept_count: int = 0
    error: str = ""


@dataclass
class LegadoRunSummary:
    generated_at: str
    upstream_total: int
    upstream_ok: int
    raw_sources: int
    filtered_sources: int
    unique_sources: int
    probed_sources: int
    skipped_cooldown: int
    healthy_sources: int
    top_sources: int
    published: bool
    abort_reason: Optional[str] = None
    upstream_stats: list[LegadoUpstreamStat] = field(default_factory=list)
