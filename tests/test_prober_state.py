from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iptv_checker.config import Settings
from iptv_checker.http_client import HttpSample
from iptv_checker.models import ProbeResult
from iptv_checker.prober import StreamProber
from iptv_checker.state_store import HealthStateStore


class FakeHttpClient:
    def __init__(self, routes: dict[str, HttpSample]) -> None:
        self.routes = routes

    async def fetch_sample(self, url: str, *, max_bytes: int = 16384, headers=None, timeout=None) -> HttpSample:
        if url not in self.routes:
            return HttpSample(status_code=404, final_url=url, content_type="text/plain", body=b"", ttfb_ms=10.0)
        return self.routes[url]


class TestProberAndState(unittest.TestCase):
    def test_hls_master_and_segment_probe(self) -> None:
        routes = {
            "http://cdn.example.com/master.m3u8": HttpSample(
                status_code=200,
                final_url="http://cdn.example.com/master.m3u8",
                content_type="application/vnd.apple.mpegurl",
                body=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000000\nvariant/index.m3u8\n",
                ttfb_ms=40.0,
            ),
            "http://cdn.example.com/variant/index.m3u8": HttpSample(
                status_code=200,
                final_url="http://cdn.example.com/variant/index.m3u8",
                content_type="application/vnd.apple.mpegurl",
                body=b"#EXTM3U\n#EXTINF:4.0,\nseg001.ts\n",
                ttfb_ms=30.0,
            ),
            "http://cdn.example.com/variant/seg001.ts": HttpSample(
                status_code=200,
                final_url="http://cdn.example.com/variant/seg001.ts",
                content_type="video/mp2t",
                body=b"\x47" * 512,
                ttfb_ms=50.0,
            ),
            "http://cdn.example.com/hijacked.m3u8": HttpSample(
                status_code=200,
                final_url="http://cdn.example.com/hijacked.m3u8",
                content_type="text/html",
                body=b"<!DOCTYPE html><html><body>Blocked</body></html>",
                ttfb_ms=20.0,
            ),
            "http://cdn.example.com/dead_seg.m3u8": HttpSample(
                status_code=200,
                final_url="http://cdn.example.com/dead_seg.m3u8",
                content_type="application/vnd.apple.mpegurl",
                body=b"#EXTM3U\n#EXTINF:4.0,\nmissing.ts\n",
                ttfb_ms=25.0,
            ),
        }

        prober = StreamProber(FakeHttpClient(routes), Settings())  # type: ignore[arg-type]
        results = asyncio.run(
            prober.probe_many(
                [
                    "http://cdn.example.com/master.m3u8",
                    "http://cdn.example.com/hijacked.m3u8",
                    "http://cdn.example.com/dead_seg.m3u8",
                ]
            )
        )

        self.assertTrue(results["http://cdn.example.com/master.m3u8"].ok)
        self.assertEqual(results["http://cdn.example.com/master.m3u8"].stream_type, "hls")
        self.assertAlmostEqual(results["http://cdn.example.com/master.m3u8"].latency_ms, 120.0)

        self.assertFalse(results["http://cdn.example.com/hijacked.m3u8"].ok)
        self.assertEqual(results["http://cdn.example.com/hijacked.m3u8"].error, "html_response")

        self.assertFalse(results["http://cdn.example.com/dead_seg.m3u8"].ok)
        self.assertIn("segment_invalid", results["http://cdn.example.com/dead_seg.m3u8"].error)

    def test_circuit_breaker_and_revival(self) -> None:
        settings = Settings(circuit_breaker_failures=2, cooldown_hours=6)
        now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)

        with tempfile.TemporaryDirectory() as tmp:
            store = HealthStateStore(Path(tmp) / "state.json")
            url = "http://cdn.example.com/live.m3u8"

            store.record_probe(ProbeResult(url=url, ok=False, error="timeout"), settings, now)
            self.assertFalse(store.is_in_cooldown(url, now))

            store.record_probe(ProbeResult(url=url, ok=False, error="timeout"), settings, now)
            self.assertTrue(store.is_in_cooldown(url, now + timedelta(hours=1)))
            self.assertFalse(store.is_in_cooldown(url, now + timedelta(hours=7)))

            # Revival succeeds after cooldown
            rec = store.record_probe(
                ProbeResult(url=url, ok=True, latency_ms=150.0, stream_type="hls"),
                settings,
                now + timedelta(hours=7),
            )
            self.assertEqual(rec.consecutive_failures, 0)
            self.assertEqual(rec.cooldown_until, "")
            self.assertGreater(rec.score(), 0.0)

            store.save(now + timedelta(hours=7))
            reloaded = HealthStateStore(Path(tmp) / "state.json")
            reloaded.load()
            self.assertIn(url, reloaded.records)
            self.assertEqual(reloaded.records[url].success_count, 1)

    def test_probe_hard_timeout(self) -> None:
        class SlowClient:
            async def fetch_sample(self, url: str, **kwargs):
                await asyncio.sleep(1.0)
                return HttpSample(200, url, "video/mp2t", b"\x47" * 512, 1000.0)

        prober = StreamProber(SlowClient(), Settings(probe_timeout_sec=0.05))  # type: ignore[arg-type]
        results = asyncio.run(prober.probe_many(["http://slow.example.com/live.ts"]))
        self.assertFalse(results["http://slow.example.com/live.ts"].ok)
        self.assertEqual(results["http://slow.example.com/live.ts"].error, "probe_timeout")


if __name__ == "__main__":
    unittest.main()
