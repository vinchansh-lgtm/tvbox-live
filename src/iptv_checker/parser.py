from __future__ import annotations

import re

from .config import Settings
from .models import ChannelEntry, UpstreamSource
from .normalizer import (
    classify_channel,
    extract_host,
    is_blacklisted,
    is_valid_stream_url,
    normalize_channel_name,
)

_ATTR_RE = re.compile(r'([a-zA-Z0-9\-_]+)\s*=\s*"([^"]*)"')


def detect_format(content: str, hint: str = "auto") -> str:
    if hint in ("m3u", "txt"):
        return hint
    head = content.lstrip("\ufeff \t\r\n")[:512]
    if "#EXTM3U" in head or "#EXTINF" in head:
        return "m3u"
    return "txt"


def parse_playlist(
    content: str,
    source: UpstreamSource,
    settings: Settings,
) -> list[ChannelEntry]:
    fmt = detect_format(content, source.format)
    if fmt == "m3u":
        return parse_m3u(content, source, settings)
    return parse_txt(content, source, settings)


def parse_m3u(
    content: str,
    source: UpstreamSource,
    settings: Settings,
) -> list[ChannelEntry]:
    entries: list[ChannelEntry] = []
    lines = content.lstrip("\ufeff").splitlines()

    current_meta: dict[str, str] | None = None
    current_raw_name = ""
    extgrp = ""

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            attrs = dict(_ATTR_RE.findall(line))
            comma_idx = line.rfind(",")
            current_raw_name = line[comma_idx + 1 :].strip() if comma_idx != -1 else attrs.get("tvg-name", "")
            current_meta = attrs
            continue
        if line.startswith("#EXTGRP:"):
            extgrp = line.split(":", 1)[1].strip()
            continue
        if line.startswith("#"):
            continue

        # Stream URL line
        url = line
        if current_meta is None:
            continue

        raw_name = current_raw_name or current_meta.get("tvg-name", "")
        raw_group = current_meta.get("group-title", "") or extgrp
        _append_entry(
            entries=entries,
            raw_name=raw_name,
            raw_group=raw_group,
            url=url,
            source=source,
            settings=settings,
            tvg_id=current_meta.get("tvg-id", ""),
            tvg_name=current_meta.get("tvg-name", ""),
            tvg_logo=current_meta.get("tvg-logo", ""),
        )
        current_meta = None
        current_raw_name = ""
        extgrp = ""

    return entries


def parse_txt(
    content: str,
    source: UpstreamSource,
    settings: Settings,
) -> list[ChannelEntry]:
    entries: list[ChannelEntry] = []
    current_group = ""

    for raw_line in content.lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if ",#genre#" in line:
            current_group = line.split(",#genre#", 1)[0].strip()
            continue
        if "," not in line:
            continue

        raw_name, raw_urls = line.split(",", 1)
        raw_name = raw_name.strip()
        # TVBox TXT supports multiple fallback URLs joined by '#'
        for candidate in raw_urls.split("#"):
            url = candidate.strip()
            # Strip optional TVBox display label after '$' (e.g. http://...$高清)
            if "$" in url:
                url = url.split("$", 1)[0].strip()
            _append_entry(
                entries=entries,
                raw_name=raw_name,
                raw_group=current_group,
                url=url,
                source=source,
                settings=settings,
            )

    return entries


def _append_entry(
    *,
    entries: list[ChannelEntry],
    raw_name: str,
    raw_group: str,
    url: str,
    source: UpstreamSource,
    settings: Settings,
    tvg_id: str = "",
    tvg_name: str = "",
    tvg_logo: str = "",
) -> None:
    allow_ipv6 = settings.allow_ipv6 or source.skip_probe
    if not raw_name or not is_valid_stream_url(url, allow_ipv6=allow_ipv6):
        return
    if settings.blocked_hosts and extract_host(url) in {h.lower() for h in settings.blocked_hosts}:
        return
    if is_blacklisted(raw_name, raw_group, settings):
        return

    norm_name = normalize_channel_name(raw_name, settings.channel_aliases)
    if not norm_name:
        return
    effective_group = raw_group or source.default_group
    group = classify_channel(norm_name, effective_group)
    if group == "其他频道" and source.default_group:
        group = source.default_group
    entries.append(
        ChannelEntry(
            raw_name=raw_name,
            name=norm_name,
            group=group,
            url=url,
            source_name=source.name,
            tvg_id=tvg_id,
            tvg_name=tvg_name or norm_name,
            tvg_logo=tvg_logo,
            source_priority=source.priority,
            skip_probe=source.skip_probe,
        )
    )
