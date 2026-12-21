from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import UpstreamSource


DEFAULT_GROUP_ORDER = [
    "央视频道",
    "卫视频道",
    "港澳台频道",
    "影视轮播",
    "体育频道",
    "少儿动画",
    "纪录科教",
    "地方频道",
    "其他频道",
]

DEFAULT_BLACKLIST_KEYWORDS = [
    "购物",
    "测试",
    "test",
    "广告",
    "导视",
]


@dataclass
class Settings:
    concurrency: int = 80
    connect_timeout_sec: float = 3.5
    read_timeout_sec: float = 4.0
    probe_timeout_sec: float = 8.0
    fetch_timeout_sec: float = 15.0
    max_streams_per_channel: int = 5
    max_ipv6_streams_per_channel: int = 3
    max_probe_urls: int = 1500
    allow_ipv6: bool = True
    verify_hls_segment: bool = True
    segment_sample_bytes: int = 4096
    min_speed_kbps: float = 0.0
    circuit_breaker_failures: int = 3
    cooldown_hours: int = 12
    stale_days: int = 7
    min_valid_streams_to_publish: int = 10
    epg_url: str = "https://epg.112114.xyz/pp.xml"
    live_base_url: str = ""
    user_agent: str = "okhttp/4.12.0"
    group_order: list[str] = field(default_factory=lambda: list(DEFAULT_GROUP_ORDER))
    blacklist_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_BLACKLIST_KEYWORDS))
    channel_aliases: dict[str, str] = field(default_factory=dict)
    keep_unknown_groups: bool = True
    prefer_china_direct: bool = True
    preferred_hosts: list[str] = field(default_factory=list)
    deprioritized_hosts: list[str] = field(default_factory=list)
    blocked_hosts: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Settings:
        defaults = cls()
        return cls(
            concurrency=int(data.get("concurrency", defaults.concurrency)),
            connect_timeout_sec=float(data.get("connect_timeout_sec", defaults.connect_timeout_sec)),
            read_timeout_sec=float(data.get("read_timeout_sec", defaults.read_timeout_sec)),
            probe_timeout_sec=float(data.get("probe_timeout_sec", defaults.probe_timeout_sec)),
            fetch_timeout_sec=float(data.get("fetch_timeout_sec", defaults.fetch_timeout_sec)),
            max_streams_per_channel=int(data.get("max_streams_per_channel", defaults.max_streams_per_channel)),
            max_ipv6_streams_per_channel=int(
                data.get("max_ipv6_streams_per_channel", defaults.max_ipv6_streams_per_channel)
            ),
            max_probe_urls=int(data.get("max_probe_urls", defaults.max_probe_urls)),
            allow_ipv6=bool(data.get("allow_ipv6", defaults.allow_ipv6)),
            verify_hls_segment=bool(data.get("verify_hls_segment", defaults.verify_hls_segment)),
            segment_sample_bytes=int(data.get("segment_sample_bytes", defaults.segment_sample_bytes)),
            min_speed_kbps=float(data.get("min_speed_kbps", defaults.min_speed_kbps)),
            circuit_breaker_failures=int(data.get("circuit_breaker_failures", defaults.circuit_breaker_failures)),
            cooldown_hours=int(data.get("cooldown_hours", defaults.cooldown_hours)),
            stale_days=int(data.get("stale_days", defaults.stale_days)),
            min_valid_streams_to_publish=int(
                data.get("min_valid_streams_to_publish", defaults.min_valid_streams_to_publish)
            ),
            epg_url=str(data.get("epg_url", defaults.epg_url)),
            live_base_url=str(data.get("live_base_url", defaults.live_base_url)),
            user_agent=str(data.get("user_agent", defaults.user_agent)),
            group_order=list(data.get("group_order", defaults.group_order)),
            blacklist_keywords=list(data.get("blacklist_keywords", defaults.blacklist_keywords)),
            channel_aliases=dict(data.get("channel_aliases", defaults.channel_aliases)),
            keep_unknown_groups=bool(data.get("keep_unknown_groups", defaults.keep_unknown_groups)),
            prefer_china_direct=bool(data.get("prefer_china_direct", defaults.prefer_china_direct)),
            preferred_hosts=list(data.get("preferred_hosts", defaults.preferred_hosts)),
            deprioritized_hosts=list(data.get("deprioritized_hosts", defaults.deprioritized_hosts)),
            blocked_hosts=list(data.get("blocked_hosts", defaults.blocked_hosts)),
        )


def load_settings(path: Path) -> Settings:
    if not path.exists():
        return Settings()
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Settings.from_dict(raw)


def load_sources(path: Path) -> list[UpstreamSource]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("sources", []) if isinstance(raw, dict) else raw
    sources: list[UpstreamSource] = []
    for item in items:
        if not item.get("enabled", True):
            continue
        url = str(item.get("url", "")).strip()
        if not url:
            continue
        sources.append(
            UpstreamSource(
                name=str(item.get("name", url)),
                url=url,
                format=str(item.get("format", "auto")).lower(),
                enabled=True,
                priority=int(item.get("priority", 100)),
                default_group=str(item.get("default_group", "")),
                skip_probe=bool(item.get("skip_probe", False)),
                headers=dict(item.get("headers", {})),
            )
        )
    return sources
