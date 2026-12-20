from __future__ import annotations

import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlparse

from .config import LegadoSettings
from .models import BookSourceEntry, LegadoUpstream

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def canonicalize_source_url(url: str) -> str:
    """Normalize a Legado bookSourceUrl for deduplication and HTTP probing."""
    url = url.strip()
    if not url:
        return ""
    # Some Legado sources attach comments after '#' (e.g. https://a.com#tag)
    if "#" in url:
        url = url.split("#", 1)[0].strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    host = parsed.hostname
    if not host or host.lower() == "localhost":
        return ""
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast:
            return ""
    except ValueError:
        if "." not in host:
            return ""
    return url.rstrip("/")


def _has_content_rule(raw: dict[str, Any]) -> bool:
    rule_content = raw.get("ruleContent")
    if isinstance(rule_content, dict):
        return bool(str(rule_content.get("content", "")).strip())
    return False


def _has_search_or_explore(raw: dict[str, Any]) -> bool:
    search_url = str(raw.get("searchUrl") or "").strip()
    rule_search = raw.get("ruleSearch")
    has_search = bool(search_url) and isinstance(rule_search, dict) and bool(rule_search)
    explore_url = str(raw.get("exploreUrl") or "").strip()
    return has_search or bool(explore_url)


def is_mainland_web_novel_source(raw: dict[str, Any], settings: LegadoSettings) -> bool:
    """Keep only valid Chinese text web-novel sources (bookSourceType == 0)."""
    if not isinstance(raw, dict):
        return False

    # 0 = text novel; reject audio(1), image/comic(2), file(3)
    src_type = raw.get("bookSourceType", 0)
    try:
        if int(src_type) != 0:
            return False
    except (TypeError, ValueError):
        return False

    if raw.get("enabled") is False:
        return False

    name = str(raw.get("bookSourceName") or "").strip()
    group = str(raw.get("bookSourceGroup") or "").strip()
    comment = str(raw.get("bookSourceComment") or "").strip()
    url = canonicalize_source_url(str(raw.get("bookSourceUrl") or ""))

    if not name or not url:
        return False

    if settings.require_chinese_name and not (_CJK_RE.search(name) or _CJK_RE.search(group)):
        return False

    # Skip sources requiring login UI
    if str(raw.get("loginUrl") or "").strip():
        return False

    explore_sample = str(raw.get("exploreUrl") or "")[:300]
    haystack = f"{name} {group} {comment} {explore_sample}".lower()
    for kw in settings.blacklist_keywords:
        if kw and kw.lower() in haystack:
            return False

    if not _has_content_rule(raw) or not _has_search_or_explore(raw):
        return False

    return True


def parse_legado_json(
    text: str,
    upstream: LegadoUpstream,
    settings: LegadoSettings,
) -> tuple[int, list[BookSourceEntry]]:
    """Parse upstream Legado JSON array and filter to mainland web-novel sources."""
    cleaned = text.lstrip("\ufeff \t\r\n")
    data = json.loads(cleaned)
    if isinstance(data, dict):
        # Some repos wrap array in {"sources": [...]} or single object
        if isinstance(data.get("bookSourceUrl"), str):
            items = [data]
        else:
            items = []
            for val in data.values():
                if isinstance(val, list):
                    items = val
                    break
    elif isinstance(data, list):
        items = data
    else:
        return 0, []

    entries: list[BookSourceEntry] = []
    for raw in items:
        if not is_mainland_web_novel_source(raw, settings):
            continue
        canon_url = canonicalize_source_url(str(raw.get("bookSourceUrl") or ""))
        if not canon_url:
            continue
        entries.append(
            BookSourceEntry(
                canonical_url=canon_url,
                name=str(raw.get("bookSourceName") or "").strip(),
                group=str(raw.get("bookSourceGroup") or "").strip(),
                raw=dict(raw),
                source_name=upstream.name,
                source_priority=upstream.priority,
            )
        )
    return len(items), entries


def deduplicate_book_sources(entries: list[BookSourceEntry]) -> dict[str, BookSourceEntry]:
    """Deduplicate by canonical URL, preferring higher-priority upstreams and newer rules."""
    by_url: dict[str, BookSourceEntry] = {}
    for entry in entries:
        existing = by_url.get(entry.canonical_url)
        if existing is None:
            by_url[entry.canonical_url] = entry
            continue
        if entry.source_priority < existing.source_priority:
            by_url[entry.canonical_url] = entry
        elif entry.source_priority == existing.source_priority:
            new_ts = int(entry.raw.get("lastUpdateTime") or 0)
            old_ts = int(existing.raw.get("lastUpdateTime") or 0)
            if new_ts > old_ts:
                by_url[entry.canonical_url] = entry
    return by_url
