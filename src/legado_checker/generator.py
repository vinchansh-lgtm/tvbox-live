from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .config import LegadoSettings
from .models import LegadoRunSummary, RankedBookSource


def build_legado_payload(
    ranked: list[RankedBookSource],
    settings: LegadoSettings,
) -> list[dict[str, Any]]:
    """Sort verified sources by health score & latency and populate Legado native ranking fields."""
    ordered = sorted(
        ranked,
        key=lambda x: (-x.score, x.latency_ms, x.entry.source_priority, x.entry.canonical_url),
    )

    now_ms = int(time.time() * 1000)
    output: list[dict[str, Any]] = []
    for idx, item in enumerate(ordered, start=1):
        obj = dict(item.entry.raw)
        obj["enabled"] = True
        obj["customOrder"] = idx
        obj["weight"] = max(1, int(round(item.score)))
        obj["respondTime"] = max(1, int(round(item.latency_ms)))
        obj["lastUpdateTime"] = now_ms

        existing_group = str(obj.get("bookSourceGroup") or "").strip()
        tag = settings.default_group_tag.strip()
        if tag:
            parts = [p.strip() for p in existing_group.replace(";", ",").split(",") if p.strip()]
            if tag not in parts:
                parts.insert(0, tag)
            obj["bookSourceGroup"] = ",".join(parts)

        output.append(obj)
    return output


def render_legado_status(summary: LegadoRunSummary) -> str:
    payload = {
        "generated_at": summary.generated_at,
        "published": summary.published,
        "abort_reason": summary.abort_reason,
        "upstream_total": summary.upstream_total,
        "upstream_ok": summary.upstream_ok,
        "raw_sources": summary.raw_sources,
        "filtered_sources": summary.filtered_sources,
        "unique_sources": summary.unique_sources,
        "probed_sources": summary.probed_sources,
        "skipped_cooldown": summary.skipped_cooldown,
        "healthy_sources": summary.healthy_sources,
        "top_sources": summary.top_sources,
        "upstreams": [
            {
                "name": st.name,
                "url": st.url,
                "ok": st.ok,
                "raw_count": st.raw_count,
                "kept_count": st.kept_count,
                "error": st.error,
            }
            for st in summary.upstream_stats
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_legado_outputs(
    *,
    output_dir: Path,
    payload: list[dict[str, Any]],
    summary: LegadoRunSummary,
    settings: LegadoSettings,
    publish_sources: bool,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "status.json").write_text(render_legado_status(summary), encoding="utf-8")

    if not publish_sources:
        return

    (output_dir / "book_sources.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    top_payload = payload[: settings.top_sources_limit]
    (output_dir / "book_sources_top.json").write_text(
        json.dumps(top_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
