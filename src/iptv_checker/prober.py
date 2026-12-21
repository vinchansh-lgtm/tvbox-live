from __future__ import annotations

import asyncio
import logging
from urllib.parse import urljoin

from .config import Settings
from .http_client import AsyncHttpClient
from .models import ProbeResult

logger = logging.getLogger("iptv_checker")

_HTML_MARKERS = (b"<!doctype html", b"<html", b"<head>", b"<title>")
_M3U8_MAX_BYTES = 256 * 1024
_SEGMENT_SAMPLE_BYTES = 4096
_DIRECT_SAMPLE_BYTES = 8192


def _looks_like_html(data: bytes) -> bool:
    head = data.lstrip()[:256].lower()
    return any(marker in head for marker in _HTML_MARKERS)


def _is_hls_response(url: str, content_type: str, body: bytes) -> bool:
    low_ct = content_type.lower()
    if "mpegurl" in low_ct or "m3u8" in url.lower():
        return True
    if body.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"#EXTM3U"):
        return True
    return False


def _extract_first_uri_from_m3u8(playlist_text: str, base_url: str) -> tuple[str | None, bool]:
    """Return (first_uri, is_master_playlist) from an HLS playlist."""
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    is_master = any(ln.startswith("#EXT-X-STREAM-INF") for ln in lines)

    expect_variant = False
    for line in lines:
        if line.startswith("#EXT-X-STREAM-INF"):
            expect_variant = True
            continue
        if line.startswith("#"):
            continue
        uri = urljoin(base_url, line)
        if is_master:
            if expect_variant:
                return uri, True
        else:
            return uri, False
    return None, is_master


class StreamProber:
    """Concurrent IPTV stream prober with HLS segment verification."""

    def __init__(self, client: AsyncHttpClient, settings: Settings) -> None:
        self.client = client
        self.settings = settings

    async def probe_many(self, urls: list[str]) -> dict[str, ProbeResult]:
        sem = asyncio.Semaphore(max(1, self.settings.concurrency))
        total = len(urls)
        done = 0
        ok_count = 0

        async def _tracked(u: str) -> ProbeResult:
            nonlocal done, ok_count
            res = await self._probe_with_sem(u, sem)
            done += 1
            if res.ok:
                ok_count += 1
            if total >= 200 and (done % 250 == 0 or done == total):
                logger.info("Probe progress: %d/%d (healthy so far: %d)", done, total, ok_count)
            return res

        tasks = [_tracked(u) for u in urls]
        results = await asyncio.gather(*tasks)
        return {res.url: res for res in results}

    async def _probe_with_sem(self, url: str, sem: asyncio.Semaphore) -> ProbeResult:
        async with sem:
            try:
                return await asyncio.wait_for(
                    self.probe_one(url),
                    timeout=self.settings.probe_timeout_sec,
                )
            except asyncio.TimeoutError:
                return ProbeResult(url=url, ok=False, error="probe_timeout")

    async def probe_one(self, url: str) -> ProbeResult:
        initial_bytes = max(_M3U8_MAX_BYTES, self.settings.segment_sample_bytes)
        try:
            sample = await self.client.fetch_sample(
                url,
                max_bytes=initial_bytes,
            )
        except Exception as exc:
            return ProbeResult(url=url, ok=False, error=f"fetch_error:{type(exc).__name__}")

        if sample.status_code not in (200, 206):
            return ProbeResult(
                url=url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                error=f"http_{sample.status_code}",
            )

        if not sample.body:
            return ProbeResult(
                url=url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                error="empty_body",
            )

        if _looks_like_html(sample.body):
            return ProbeResult(
                url=url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                error="html_response",
            )

        if _is_hls_response(sample.final_url, sample.content_type, sample.body):
            return await self._verify_hls(
                original_url=url,
                playlist_url=sample.final_url,
                playlist_bytes=sample.body,
                base_latency_ms=sample.ttfb_ms,
                depth=0,
            )

        # Direct media stream (MPEG-TS / FLV / MP4 / octet-stream)
        if len(sample.body) < 128:
            return ProbeResult(
                url=url,
                ok=False,
                status_code=sample.status_code,
                latency_ms=sample.ttfb_ms,
                stream_type="direct",
                bytes_read=len(sample.body),
                error="too_short",
            )

        elapsed_ms = sample.total_ms if sample.total_ms > 0 else sample.ttfb_ms
        if self.settings.min_speed_kbps > 0 and elapsed_ms > 0:
            speed_kbps = (len(sample.body) / 1024.0) / (elapsed_ms / 1000.0)
            if speed_kbps < self.settings.min_speed_kbps:
                return ProbeResult(
                    url=url,
                    ok=False,
                    status_code=sample.status_code,
                    latency_ms=elapsed_ms,
                    stream_type="direct",
                    bytes_read=len(sample.body),
                    error=f"too_slow:{speed_kbps:.0f}KB/s",
                )

        return ProbeResult(
            url=url,
            ok=True,
            status_code=sample.status_code,
            latency_ms=elapsed_ms,
            stream_type="direct",
            bytes_read=len(sample.body),
        )

    async def _verify_hls(
        self,
        *,
        original_url: str,
        playlist_url: str,
        playlist_bytes: bytes,
        base_latency_ms: float,
        depth: int,
    ) -> ProbeResult:
        text = playlist_bytes.decode("utf-8", errors="replace")
        if "#EXTM3U" not in text:
            return ProbeResult(
                url=original_url,
                ok=False,
                latency_ms=base_latency_ms,
                stream_type="hls",
                error="invalid_m3u8",
            )

        next_uri, is_master = _extract_first_uri_from_m3u8(text, playlist_url)
        if not next_uri:
            return ProbeResult(
                url=original_url,
                ok=False,
                latency_ms=base_latency_ms,
                stream_type="hls",
                error="empty_m3u8",
            )

        if is_master:
            if depth >= 2:
                return ProbeResult(
                    url=original_url,
                    ok=False,
                    latency_ms=base_latency_ms,
                    stream_type="hls",
                    error="master_depth_exceeded",
                )
            try:
                variant = await self.client.fetch_sample(next_uri, max_bytes=_M3U8_MAX_BYTES)
            except Exception as exc:
                return ProbeResult(
                    url=original_url,
                    ok=False,
                    latency_ms=base_latency_ms,
                    stream_type="hls",
                    error=f"variant_error:{type(exc).__name__}",
                )
            if variant.status_code not in (200, 206) or not variant.body:
                return ProbeResult(
                    url=original_url,
                    ok=False,
                    status_code=variant.status_code,
                    latency_ms=base_latency_ms,
                    stream_type="hls",
                    error=f"variant_http_{variant.status_code}",
                )
            return await self._verify_hls(
                original_url=original_url,
                playlist_url=variant.final_url,
                playlist_bytes=variant.body,
                base_latency_ms=base_latency_ms + variant.ttfb_ms,
                depth=depth + 1,
            )

        if not self.settings.verify_hls_segment:
            return ProbeResult(
                url=original_url,
                ok=True,
                status_code=200,
                latency_ms=base_latency_ms,
                stream_type="hls",
                bytes_read=len(playlist_bytes),
            )

        # Verify first media segment actually returns non-HTML bytes at acceptable speed
        sample_size = max(_SEGMENT_SAMPLE_BYTES, self.settings.segment_sample_bytes)
        try:
            seg = await self.client.fetch_sample(next_uri, max_bytes=sample_size)
        except Exception as exc:
            return ProbeResult(
                url=original_url,
                ok=False,
                latency_ms=base_latency_ms,
                stream_type="hls",
                error=f"segment_error:{type(exc).__name__}",
            )

        seg_elapsed_ms = seg.total_ms if seg.total_ms > 0 else seg.ttfb_ms
        if seg.status_code not in (200, 206) or len(seg.body) < 128 or _looks_like_html(seg.body):
            return ProbeResult(
                url=original_url,
                ok=False,
                status_code=seg.status_code,
                latency_ms=base_latency_ms + seg_elapsed_ms,
                stream_type="hls",
                bytes_read=len(seg.body),
                error=f"segment_invalid_{seg.status_code}",
            )

        if self.settings.min_speed_kbps > 0 and seg_elapsed_ms > 0:
            speed_kbps = (len(seg.body) / 1024.0) / (seg_elapsed_ms / 1000.0)
            if speed_kbps < self.settings.min_speed_kbps:
                return ProbeResult(
                    url=original_url,
                    ok=False,
                    status_code=seg.status_code,
                    latency_ms=base_latency_ms + seg_elapsed_ms,
                    stream_type="hls",
                    bytes_read=len(seg.body),
                    error=f"segment_too_slow:{speed_kbps:.0f}KB/s",
                )

        return ProbeResult(
            url=original_url,
            ok=True,
            status_code=seg.status_code,
            latency_ms=base_latency_ms + seg_elapsed_ms,
            stream_type="hls",
            bytes_read=len(seg.body),
        )
