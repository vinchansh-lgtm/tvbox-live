from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .config import Settings
from .models import RankedStream, RunSummary
from .normalizer import channel_sort_key, host_priority_tier


def group_and_trim_streams(
    ranked_streams: list[RankedStream],
    settings: Settings,
) -> dict[str, dict[str, list[RankedStream]]]:
    """Group streams by category -> channel name, keep top N fastest/highest-scoring per channel."""
    grouped: dict[str, dict[str, list[RankedStream]]] = defaultdict(lambda: defaultdict(list))

    for item in ranked_streams:
        grouped[item.entry.group][item.entry.name].append(item)

    ordered: dict[str, dict[str, list[RankedStream]]] = {}
    group_rank = {g: idx for idx, g in enumerate(settings.group_order)}

    sorted_groups = sorted(
        grouped.keys(),
        key=lambda g: (group_rank.get(g, len(group_rank)), g),
    )

    for group in sorted_groups:
        if not settings.keep_unknown_groups and group not in group_rank:
            continue
        channels = grouped[group]
        ordered_channels: dict[str, list[RankedStream]] = {}
        for ch_name in sorted(channels.keys(), key=channel_sort_key):
            candidates = channels[ch_name]
            ipv6_items = [x for x in candidates if x.is_ipv6]
            ipv4_items = [x for x in candidates if not x.is_ipv6]

            ipv6_items.sort(key=lambda x: (x.entry.source_priority, x.latency_ms, x.entry.url))
            ipv4_items.sort(
                key=lambda x: (
                    host_priority_tier(x.entry.url, settings),
                    -x.score,
                    x.latency_ms,
                    x.entry.source_priority,
                    x.entry.url,
                )
            )

            ordered_channels[ch_name] = (
                ipv6_items[: settings.max_ipv6_streams_per_channel]
                + ipv4_items[: settings.max_streams_per_channel]
            )
        if ordered_channels:
            ordered[group] = ordered_channels

    return ordered


def render_tvbox_txt(grouped: dict[str, dict[str, list[RankedStream]]]) -> str:
    """Render standard TVBox TXT live playlist."""
    lines: list[str] = []
    for group, channels in grouped.items():
        lines.append(f"{group},#genre#")
        for ch_name, streams in channels.items():
            for item in streams:
                lines.append(f"{ch_name},{item.entry.url}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_m3u(grouped: dict[str, dict[str, list[RankedStream]]], settings: Settings) -> str:
    """Render standard M3U playlist with EPG header and group-title."""
    header = "#EXTM3U"
    if settings.epg_url:
        header = f'#EXTM3U x-tvg-url="{settings.epg_url}"'
    lines: list[str] = [header]

    for group, channels in grouped.items():
        for ch_name, streams in channels.items():
            for item in streams:
                attrs: list[str] = []
                if item.entry.tvg_id:
                    attrs.append(f'tvg-id="{_esc(item.entry.tvg_id)}"')
                tvg_name = item.entry.tvg_name or ch_name
                attrs.append(f'tvg-name="{_esc(tvg_name)}"')
                if item.entry.tvg_logo:
                    attrs.append(f'tvg-logo="{_esc(item.entry.tvg_logo)}"')
                attrs.append(f'group-title="{_esc(group)}"')
                lines.append(f"#EXTINF:-1 {' '.join(attrs)},{ch_name}")
                lines.append(item.entry.url)

    return "\n".join(lines) + "\n"


def render_tvbox_json(settings: Settings, live_txt_url: str) -> str:
    """Render a minimal TVBox-compatible JSON config pointing to the generated live.txt."""
    live_entry: dict[str, object] = {
        "name": "自动巡检直播源",
        "type": 0,
        "url": live_txt_url,
        "playerType": 1,
        "ua": settings.user_agent,
    }
    if settings.epg_url:
        live_entry["epg"] = settings.epg_url

    payload = {
        "lives": [live_entry],
        "sites": [],
        "parses": [],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def render_status_json(summary: RunSummary) -> str:
    payload = {
        "generated_at": summary.generated_at,
        "published": summary.published,
        "abort_reason": summary.abort_reason,
        "upstream_total": summary.upstream_total,
        "upstream_ok": summary.upstream_ok,
        "raw_entries": summary.raw_entries,
        "unique_urls": summary.unique_urls,
        "probed_urls": summary.probed_urls,
        "skipped_cooldown": summary.skipped_cooldown,
        "healthy_urls": summary.healthy_urls,
        "ipv6_passthrough_urls": summary.ipv6_passthrough_urls,
        "output_channels": summary.output_channels,
        "output_streams": summary.output_streams,
        "group_counts": summary.group_counts,
        "upstreams": [
            {
                "name": st.name,
                "url": st.url,
                "ok": st.ok,
                "parsed_count": st.parsed_count,
                "error": st.error,
            }
            for st in summary.upstream_stats
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_outputs(
    *,
    output_dir: Path,
    grouped: dict[str, dict[str, list[RankedStream]]],
    summary: RunSummary,
    settings: Settings,
    publish_playlists: bool,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "status.json").write_text(render_status_json(summary), encoding="utf-8")

    if not publish_playlists:
        return

    (output_dir / "live.txt").write_text(render_tvbox_txt(grouped), encoding="utf-8")
    (output_dir / "live.m3u").write_text(render_m3u(grouped, settings), encoding="utf-8")

    live_txt_url = (
        f"{settings.live_base_url.rstrip('/')}/live.txt"
        if settings.live_base_url
        else "./live.txt"
    )
    (output_dir / "tvbox.json").write_text(
        render_tvbox_json(settings, live_txt_url),
        encoding="utf-8",
    )


def _esc(val: str) -> str:
    return val.replace('"', "'").replace("\n", " ").strip()
