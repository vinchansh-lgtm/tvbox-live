from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from .config import Settings, load_settings, load_sources
from .generator import group_and_trim_streams, write_outputs
from .http_client import AsyncHttpClient
from .models import ChannelEntry, RankedStream, RunSummary, UpstreamSource, UpstreamStat
from .normalizer import host_priority_tier, is_ipv6_url
from .parser import parse_playlist
from .prober import StreamProber
from .state_store import HealthStateStore, format_iso, utc_now

logger = logging.getLogger("iptv_checker")


async def _fetch_upstream(
    client: AsyncHttpClient,
    source: UpstreamSource,
    settings: Settings,
) -> tuple[UpstreamStat, list[ChannelEntry]]:
    try:
        text = await client.fetch_text(
            source.url,
            headers=source.headers or None,
            timeout=settings.fetch_timeout_sec,
        )
        entries = parse_playlist(text, source, settings)
        return (
            UpstreamStat(name=source.name, url=source.url, ok=True, parsed_count=len(entries)),
            entries,
        )
    except Exception as exc:
        logger.warning("Upstream failed [%s]: %s", source.name, exc)
        return (
            UpstreamStat(
                name=source.name,
                url=source.url,
                ok=False,
                parsed_count=0,
                error=f"{type(exc).__name__}: {exc}",
            ),
            [],
        )


def _deduplicate_entries(entries: list[ChannelEntry]) -> dict[str, ChannelEntry]:
    """Deduplicate by stream URL, keeping the highest-priority / richest metadata entry."""
    by_url: dict[str, ChannelEntry] = {}
    for entry in entries:
        existing = by_url.get(entry.url)
        if existing is None:
            by_url[entry.url] = entry
            continue
        if entry.source_priority < existing.source_priority:
            # Preserve tvg metadata if higher-priority entry lacks it
            if not entry.tvg_logo and existing.tvg_logo:
                entry.tvg_logo = existing.tvg_logo
            if not entry.tvg_id and existing.tvg_id:
                entry.tvg_id = existing.tvg_id
            by_url[entry.url] = entry
        else:
            if not existing.tvg_logo and entry.tvg_logo:
                existing.tvg_logo = entry.tvg_logo
            if not existing.tvg_id and entry.tvg_id:
                existing.tvg_id = entry.tvg_id
    return by_url


async def run_pipeline(
    *,
    sources_path: Path,
    settings_path: Path,
    state_path: Path,
    output_dir: Path,
    dry_run: bool = False,
    live_base_url_override: str = "",
) -> RunSummary:
    now = utc_now()
    settings = load_settings(settings_path)
    if live_base_url_override:
        settings.live_base_url = live_base_url_override

    sources = load_sources(sources_path)
    state = HealthStateStore(state_path)
    state.load()

    async with AsyncHttpClient(
        user_agent=settings.user_agent,
        connect_timeout=settings.connect_timeout_sec,
        read_timeout=settings.read_timeout_sec,
        max_connections=max(40, settings.concurrency * 2),
    ) as client:
        # 1. Fetch & parse all enabled upstream sources concurrently
        fetch_results = await asyncio.gather(
            *[_fetch_upstream(client, src, settings) for src in sources]
        )

        upstream_stats: list[UpstreamStat] = []
        raw_entries: list[ChannelEntry] = []
        allowed_groups = set(settings.group_order)
        for stat, entries in fetch_results:
            upstream_stats.append(stat)
            if settings.keep_unknown_groups:
                raw_entries.extend(entries)
            else:
                raw_entries.extend(e for e in entries if e.group in allowed_groups)

        unique_map = _deduplicate_entries(raw_entries)

        # Separate passthrough IPv6 curated sources from active-probe IPv4 sources
        passthrough_entries: list[ChannelEntry] = []
        probe_candidates: dict[str, ChannelEntry] = {}
        for url, entry in unique_map.items():
            if entry.skip_probe:
                passthrough_entries.append(entry)
            else:
                probe_candidates[url] = entry

        state.mark_seen(set(probe_candidates.keys()), now)

        # 2. Filter out URLs currently in circuit-breaker cooldown
        urls_to_probe: list[str] = []
        skipped_cooldown = 0
        for url in probe_candidates:
            if state.is_in_cooldown(url, now):
                skipped_cooldown += 1
            else:
                urls_to_probe.append(url)

        # Prioritize China-direct / preferred hosts and previously healthy URLs if total exceeds max_probe_urls
        urls_to_probe.sort(
            key=lambda u: (
                host_priority_tier(u, settings),
                -(state.records[u].score() if u in state.records else 0.0),
                probe_candidates[u].source_priority,
            )
        )
        if len(urls_to_probe) > settings.max_probe_urls:
            urls_to_probe = urls_to_probe[: settings.max_probe_urls]

        logger.info(
            "Fetched %d raw entries (%d unique URLs: %d passthrough IPv6, %d probe candidates), probing %d (skipped %d in cooldown)",
            len(raw_entries),
            len(unique_map),
            len(passthrough_entries),
            len(probe_candidates),
            len(urls_to_probe),
            skipped_cooldown,
        )

        # 3. Probe IPv4 streams concurrently
        prober = StreamProber(client, settings)
        probe_results = await prober.probe_many(urls_to_probe)

    # 4. Update health scores and collect passing streams
    ranked: list[RankedStream] = []
    for entry in passthrough_entries:
        ranked.append(
            RankedStream(
                entry=entry,
                latency_ms=0.0,
                score=100.0,
                stream_type="ipv6_passthrough",
                is_ipv6=True,
            )
        )

    probed_healthy = 0
    for url, res in probe_results.items():
        health = state.record_probe(res, settings, now)
        if res.ok:
            probed_healthy += 1
            ranked.append(
                RankedStream(
                    entry=probe_candidates[url],
                    latency_ms=round(res.latency_ms, 1),
                    score=health.score(),
                    stream_type=res.stream_type,
                    is_ipv6=is_ipv6_url(url),
                )
            )

    state.prune_stale(settings.stale_days, now)
    if not dry_run:
        state.save(now)

    grouped = group_and_trim_streams(ranked, settings)
    group_counts = {
        group: sum(len(streams) for streams in channels.values())
        for group, channels in grouped.items()
    }
    output_channels = sum(len(channels) for channels in grouped.values())
    output_streams = sum(group_counts.values())

    # 5. Safety guard: do not overwrite known-good playlists if valid count is too low
    published = True
    abort_reason: str | None = None
    if output_streams < settings.min_valid_streams_to_publish:
        published = False
        abort_reason = (
            f"Valid streams ({output_streams}) below min_valid_streams_to_publish "
            f"({settings.min_valid_streams_to_publish}); keeping previous playlists."
        )
        logger.warning(abort_reason)

    summary = RunSummary(
        generated_at=format_iso(now),
        upstream_total=len(sources),
        upstream_ok=sum(1 for st in upstream_stats if st.ok),
        raw_entries=len(raw_entries),
        unique_urls=len(unique_map),
        probed_urls=len(urls_to_probe),
        skipped_cooldown=skipped_cooldown,
        healthy_urls=probed_healthy,
        ipv6_passthrough_urls=len(passthrough_entries),
        output_channels=output_channels,
        output_streams=output_streams,
        published=published and not dry_run,
        abort_reason=abort_reason,
        group_counts=group_counts,
        upstream_stats=upstream_stats,
    )

    if not dry_run:
        write_outputs(
            output_dir=output_dir,
            grouped=grouped,
            summary=summary,
            settings=settings,
            publish_playlists=published,
        )

    return summary
