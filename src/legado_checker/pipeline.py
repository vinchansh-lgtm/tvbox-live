from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from iptv_checker.http_client import AsyncHttpClient
from iptv_checker.state_store import HealthStateStore, format_iso, utc_now

from .config import LegadoSettings, load_legado_settings, load_legado_sources
from .filter import deduplicate_book_sources, parse_legado_json
from .generator import build_legado_payload, write_legado_outputs
from .models import (
    BookSourceEntry,
    LegadoRunSummary,
    LegadoUpstream,
    LegadoUpstreamStat,
    RankedBookSource,
)
from .prober import BookSourceProber

logger = logging.getLogger("legado_checker")


async def _fetch_upstream(
    client: AsyncHttpClient,
    upstream: LegadoUpstream,
    settings: LegadoSettings,
) -> tuple[LegadoUpstreamStat, list[BookSourceEntry]]:
    try:
        text = await client.fetch_text(
            upstream.url,
            headers=upstream.headers or None,
            timeout=settings.fetch_timeout_sec,
            max_bytes=20 * 1024 * 1024,
        )
        raw_count, entries = parse_legado_json(text, upstream, settings)
        return (
            LegadoUpstreamStat(
                name=upstream.name,
                url=upstream.url,
                ok=True,
                raw_count=raw_count,
                kept_count=len(entries),
            ),
            entries,
        )
    except Exception as exc:
        logger.warning("Legado upstream failed [%s]: %s", upstream.name, exc)
        return (
            LegadoUpstreamStat(
                name=upstream.name,
                url=upstream.url,
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
            ),
            [],
        )


async def run_legado_pipeline(
    *,
    sources_path: Path,
    settings_path: Path,
    state_path: Path,
    output_dir: Path,
    dry_run: bool = False,
) -> LegadoRunSummary:
    now = utc_now()
    settings = load_legado_settings(settings_path)
    upstreams = load_legado_sources(sources_path)
    state = HealthStateStore(state_path)
    state.load()

    async with AsyncHttpClient(
        user_agent=settings.user_agent,
        connect_timeout=settings.connect_timeout_sec,
        read_timeout=settings.read_timeout_sec,
        max_connections=max(40, settings.concurrency * 2),
    ) as client:
        fetch_results = await asyncio.gather(
            *[_fetch_upstream(client, up, settings) for up in upstreams]
        )

        upstream_stats: list[LegadoUpstreamStat] = []
        filtered_entries: list[BookSourceEntry] = []
        raw_total = 0
        for stat, entries in fetch_results:
            upstream_stats.append(stat)
            raw_total += stat.raw_count
            filtered_entries.extend(entries)

        unique_map = deduplicate_book_sources(filtered_entries)
        state.mark_seen(set(unique_map.keys()), now)

        entries_to_probe: list[BookSourceEntry] = []
        skipped_cooldown = 0
        for url, entry in unique_map.items():
            if state.is_in_cooldown(url, now):
                skipped_cooldown += 1
            else:
                entries_to_probe.append(entry)

        entries_to_probe.sort(
            key=lambda e: (
                -(state.records[e.canonical_url].score() if e.canonical_url in state.records else 0.0),
                e.source_priority,
            )
        )
        if len(entries_to_probe) > settings.max_probe_sources:
            entries_to_probe = entries_to_probe[: settings.max_probe_sources]

        logger.info(
            "Legado fetched %d raw -> %d filtered (%d unique), probing %d (skipped %d cooldown)",
            raw_total,
            len(filtered_entries),
            len(unique_map),
            len(entries_to_probe),
            skipped_cooldown,
        )

        prober = BookSourceProber(client, settings)
        probe_results = await prober.probe_many(entries_to_probe)

    ranked: list[RankedBookSource] = []
    for url, res in probe_results.items():
        health = state.record_probe(res, settings, now)  # type: ignore[arg-type]
        if res.ok:
            ranked.append(
                RankedBookSource(
                    entry=unique_map[url],
                    latency_ms=round(res.latency_ms, 1),
                    score=health.score(),
                    probe_level=res.stream_type or "L1",
                )
            )

    state.prune_stale(settings.stale_days, now)
    if not dry_run:
        state.save(now)

    payload = build_legado_payload(ranked, settings)
    top_count = min(len(payload), settings.top_sources_limit)

    published = True
    abort_reason: str | None = None
    if len(payload) < settings.min_valid_sources_to_publish:
        published = False
        abort_reason = (
            f"Valid book sources ({len(payload)}) below min_valid_sources_to_publish "
            f"({settings.min_valid_sources_to_publish}); keeping previous outputs."
        )
        logger.warning(abort_reason)

    summary = LegadoRunSummary(
        generated_at=format_iso(now),
        upstream_total=len(upstreams),
        upstream_ok=sum(1 for st in upstream_stats if st.ok),
        raw_sources=raw_total,
        filtered_sources=len(filtered_entries),
        unique_sources=len(unique_map),
        probed_sources=len(entries_to_probe),
        skipped_cooldown=skipped_cooldown,
        healthy_sources=len(payload),
        top_sources=top_count,
        published=published and not dry_run,
        abort_reason=abort_reason,
        upstream_stats=upstream_stats,
    )

    if not dry_run:
        write_legado_outputs(
            output_dir=output_dir,
            payload=payload,
            summary=summary,
            settings=settings,
            publish_sources=published,
        )

    return summary
