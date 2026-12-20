from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import quote, urljoin

from iptv_checker.http_client import AsyncHttpClient
from iptv_checker.models import ProbeResult

from .config import LegadoSettings
from .models import BookSourceEntry

_SAMPLE_BYTES = 32 * 1024

_BLOCK_SIGNATURES = (
    "just a moment...",
    "attention required! | cloudflare",
    "cf-browser-verification",
    "checking your browser before accessing",
    "domain is for sale",
    "buy this domain",
    "this domain has expired",
    "sedoparking",
    "网站已关闭",
    "域名出售",
    "站点已停止",
    "该站点已被管理员停止运行",
    "无法访问此网站",
)

_TITLE_404_RE = re.compile(r"(?is)<title[^>]*>[^<]*(404|not found|error|禁止访问|页面不存在)[^<]*</title>")


def _parse_custom_headers(raw_header: object) -> dict[str, str]:
    if not raw_header:
        return {}
    if isinstance(raw_header, dict):
        return {str(k): str(v) for k, v in raw_header.items() if k and v}
    if isinstance(raw_header, str):
        text = raw_header.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return {str(k): str(v) for k, v in parsed.items() if k and v}
            except json.JSONDecodeError:
                return {}
    return {}


def _detect_blocked_or_parked(body: bytes) -> str | None:
    text = body.decode("utf-8", errors="ignore")
    low = text.lower()
    for sig in _BLOCK_SIGNATURES:
        if sig in low:
            return f"blocked:{sig[:24]}"
    if _TITLE_404_RE.search(text):
        return "title_error"
    return None


def build_simple_search_url(entry: BookSourceEntry, keyword: str) -> str | None:
    """Build a direct GET search URL if searchUrl is a plain template without JS/POST options."""
    raw_search = str(entry.raw.get("searchUrl") or "").strip()
    if not raw_search:
        return None
    low = raw_search.lower()
    # Skip complex JS or POST/JSON option syntax (e.g. "/search,{\"method\":\"POST\"}")
    if "@js:" in low or "<js>" in low or "," in raw_search:
        return None
    if "{{key}}" not in raw_search:
        return None
    # Reject unknown template expressions
    stripped = raw_search.replace("{{key}}", "").replace("{{page}}", "")
    if "{{" in stripped or "}}" in stripped:
        return None

    encoded_key = quote(keyword, safe="")
    rendered = raw_search.replace("{{key}}", encoded_key).replace("{{page}}", "1")
    return urljoin(entry.canonical_url + "/", rendered)


class BookSourceProber:
    """Concurrent prober verifying Legado book source reachability and simple GET search."""

    def __init__(self, client: AsyncHttpClient, settings: LegadoSettings) -> None:
        self.client = client
        self.settings = settings

    async def probe_many(self, entries: list[BookSourceEntry]) -> dict[str, ProbeResult]:
        sem = asyncio.Semaphore(max(1, self.settings.concurrency))
        tasks = [self._probe_with_sem(entry, sem) for entry in entries]
        results = await asyncio.gather(*tasks)
        return {res.url: res for res in results}

    async def _probe_with_sem(
        self,
        entry: BookSourceEntry,
        sem: asyncio.Semaphore,
    ) -> ProbeResult:
        async with sem:
            try:
                return await asyncio.wait_for(
                    self.probe_one(entry),
                    timeout=self.settings.probe_timeout_sec,
                )
            except asyncio.TimeoutError:
                return ProbeResult(url=entry.canonical_url, ok=False, error="probe_timeout")

    async def probe_one(self, entry: BookSourceEntry) -> ProbeResult:
        headers = _parse_custom_headers(entry.raw.get("header"))

        # L1: Probe main site URL
        try:
            sample = await self.client.fetch_sample(
                entry.canonical_url,
                max_bytes=_SAMPLE_BYTES,
                headers=headers or None,
            )
        except Exception as exc:
            return ProbeResult(
                url=entry.canonical_url,
                ok=False,
                error=f"fetch_error:{type(exc).__name__}",
            )

        if sample.status_code not in (200, 206):
            return ProbeResult(
                url=entry.canonical_url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                error=f"http_{sample.status_code}",
            )

        if len(sample.body) < 200:
            return ProbeResult(
                url=entry.canonical_url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                bytes_read=len(sample.body),
                error="empty_or_tiny_body",
            )

        blocked = _detect_blocked_or_parked(sample.body)
        if blocked:
            return ProbeResult(
                url=entry.canonical_url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                error=blocked,
            )

        # L2: Optionally verify simple GET search endpoint
        if self.settings.verify_search_url:
            search_url = build_simple_search_url(entry, self.settings.search_test_keyword)
            if search_url:
                try:
                    search_sample = await self.client.fetch_sample(
                        search_url,
                        max_bytes=_SAMPLE_BYTES,
                        headers=headers or None,
                    )
                except Exception as exc:
                    return ProbeResult(
                        url=entry.canonical_url,
                        ok=False,
                        latency_ms=sample.ttfb_ms,
                        stream_type="L2",
                        error=f"search_error:{type(exc).__name__}",
                    )
                if search_sample.status_code not in (200, 206) or len(search_sample.body) < 200:
                    return ProbeResult(
                        url=entry.canonical_url,
                        ok=False,
                        status_code=search_sample.status_code,
                        latency_ms=sample.ttfb_ms + search_sample.ttfb_ms,
                        stream_type="L2",
                        error=f"search_http_{search_sample.status_code}",
                    )
                search_blocked = _detect_blocked_or_parked(search_sample.body)
                if search_blocked:
                    return ProbeResult(
                        url=entry.canonical_url,
                        ok=False,
                        status_code=search_sample.status_code,
                        latency_ms=sample.ttfb_ms + search_sample.ttfb_ms,
                        stream_type="L2",
                        error=f"search_{search_blocked}",
                    )
                return ProbeResult(
                    url=entry.canonical_url,
                    ok=True,
                    status_code=search_sample.status_code,
                    latency_ms=(sample.ttfb_ms + search_sample.ttfb_ms) / 2.0,
                    stream_type="L2",
                    bytes_read=len(search_sample.body),
                )

        return ProbeResult(
            url=entry.canonical_url,
            ok=True,
            status_code=sample.status_code,
            latency_ms=sample.ttfb_ms,
            stream_type="L1",
            bytes_read=len(sample.body),
        )
