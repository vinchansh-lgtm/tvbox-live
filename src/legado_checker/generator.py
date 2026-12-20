from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .config import LegadoSettings
from .models import LegadoRunSummary, RankedBookSource

HOT_RECOMMEND_KEYWORDS = (
    "热门",
    "热榜",
    "排行",
    "榜单",
    "推荐",
    "畅销",
    "飙升",
    "人气",
    "月票",
    "点击",
    "精选",
    "必读",
    "新书",
    "完本",
    "最近更新",
    "最新",
    "总榜",
    "周榜",
    "日榜",
    "好评",
    "高分",
)


def count_hot_recommend_hits(raw: dict[str, Any]) -> tuple[bool, int]:
    """Return (has_explore_url, distinct_hot_keyword_hits) for a Legado book source."""
    explore = str(raw.get("exploreUrl") or "").strip()
    if not explore:
        return False, 0
    hits = sum(1 for kw in HOT_RECOMMEND_KEYWORDS if kw in explore)
    return True, hits


def prioritize_hot_explore_tabs(explore_url: str) -> str:
    """Float hot/ranking/recommendation tabs to the top of safe exploreUrl formats."""
    text = explore_url.strip()
    if not text:
        return explore_url
    low = text.lower()
    # Never mutate JS-driven explore scripts
    if "@js:" in low or "<js>" in low:
        return explore_url

    # Case 1: Flat JSON array of explore items (only reorder if no section divider headers)
    if text.startswith("[") and text.endswith("]"):
        try:
            items = json.loads(text)
        except json.JSONDecodeError:
            return explore_url
        if not isinstance(items, list) or not items:
            return explore_url
        if not all(isinstance(it, dict) for it in items):
            return explore_url
        # If any item has an empty url, it's a visual section header — keep original layout
        if any(not str(it.get("url") or "").strip() for it in items):
            return explore_url

        hot = [it for it in items if any(kw in str(it.get("title") or "") for kw in HOT_RECOMMEND_KEYWORDS)]
        rest = [it for it in items if it not in hot]
        if not hot:
            return explore_url
        return json.dumps(hot + rest, ensure_ascii=False)

    # Case 2: Standard newline-separated "Title::URL" lines
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or not all("::" in ln for ln in lines):
        return explore_url

    hot_lines: list[str] = []
    other_lines: list[str] = []
    for ln in lines:
        title = ln.split("::", 1)[0]
        if any(kw in title for kw in HOT_RECOMMEND_KEYWORDS):
            hot_lines.append(ln)
        else:
            other_lines.append(ln)

    if not hot_lines:
        return explore_url
    return "\n".join(hot_lines + other_lines)


def build_legado_payload(
    ranked: list[RankedBookSource],
    settings: LegadoSettings,
) -> list[dict[str, Any]]:
    """Sort verified sources putting hot-recommendation explore sources first."""

    def _sort_key(item: RankedBookSource) -> tuple[int, float, float, int, str]:
        has_exp, hot_hits = count_hot_recommend_hits(item.entry.raw)
        # Tier 0: has exploreUrl with hot/ranking/recommendation boards
        # Tier 1: has exploreUrl (category discovery)
        # Tier 2: search-only source
        if has_exp and hot_hits > 0:
            tier = 0
        elif has_exp:
            tier = 1
        else:
            tier = 2
        # Give a bounded bonus for richer hot boards while keeping health & speed decisive
        effective_score = item.score + min(hot_hits, 5) * 3.0
        return (
            tier,
            -effective_score,
            item.latency_ms,
            item.entry.source_priority,
            item.entry.canonical_url,
        )

    ordered = sorted(ranked, key=_sort_key)

    now_ms = int(time.time() * 1000)
    output: list[dict[str, Any]] = []
    for idx, item in enumerate(ordered, start=1):
        obj = dict(item.entry.raw)
        has_exp, hot_hits = count_hot_recommend_hits(obj)

        obj["enabled"] = True
        if has_exp:
            obj["enabledExplore"] = True
            obj["exploreUrl"] = prioritize_hot_explore_tabs(str(obj.get("exploreUrl") or ""))

        obj["customOrder"] = idx
        obj["weight"] = max(1, int(round(item.score + (10 if hot_hits > 0 else 0))))
        obj["respondTime"] = max(1, int(round(item.latency_ms)))
        obj["lastUpdateTime"] = now_ms

        existing_group = str(obj.get("bookSourceGroup") or "").strip()
        parts = [p.strip() for p in existing_group.replace(";", ",").split(",") if p.strip()]
        tag = settings.default_group_tag.strip()
        if tag and tag not in parts:
            parts.insert(0, tag)
        if hot_hits > 0 and "热门发现" not in parts:
            parts.insert(0, "热门发现")
        if parts:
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
