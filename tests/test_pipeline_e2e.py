from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iptv_checker.http_client import HttpSample
from iptv_checker.pipeline import run_pipeline


class MockAsyncHttpClient:
    def __init__(self, routes: dict[str, HttpSample], **kwargs) -> None:
        self.routes = routes

    async def __aenter__(self) -> MockAsyncHttpClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def fetch_text(self, url: str, *, headers=None, timeout=None, max_bytes=8 * 1024 * 1024) -> str:
        sample = await self.fetch_sample(url, max_bytes=max_bytes)
        if sample.status_code != 200:
            raise RuntimeError(f"HTTP {sample.status_code}")
        return sample.body.decode("utf-8")

    async def fetch_sample(self, url: str, *, max_bytes: int = 16384, headers=None, timeout=None) -> HttpSample:
        if url not in self.routes:
            return HttpSample(status_code=404, final_url=url, content_type="text/plain", body=b"", ttfb_ms=10.0)
        return self.routes[url]


class TestPipelineE2E(unittest.TestCase):
    def test_full_pipeline_and_publish_guard(self) -> None:
        m3u_playlist = """#EXTM3U
#EXTINF:-1 tvg-logo="https://img.example.com/cctv1.png" group-title="央视",CCTV-01 综合 HD
http://ok.example.com/cctv1_fast.m3u8
#EXTINF:-1 group-title="央视",CCTV1 高清
http://ok.example.com/cctv1_slow.m3u8
#EXTINF:-1 group-title="卫视",湖南卫视
http://ok.example.com/hunan.ts
#EXTINF:-1 group-title="央视",CCTV2
http://dead.example.com/cctv2.m3u8
"""
        routes = {
            "https://upstream.example.com/list.m3u": HttpSample(
                200, "https://upstream.example.com/list.m3u", "text/plain", m3u_playlist.encode("utf-8"), 20.0
            ),
            "http://ok.example.com/cctv1_fast.m3u8": HttpSample(
                200, "http://ok.example.com/cctv1_fast.m3u8", "application/vnd.apple.mpegurl", b"#EXTM3U\n#EXTINF:4,\nseg.ts\n", 30.0
            ),
            "http://ok.example.com/cctv1_slow.m3u8": HttpSample(
                200, "http://ok.example.com/cctv1_slow.m3u8", "application/vnd.apple.mpegurl", b"#EXTM3U\n#EXTINF:4,\nseg.ts\n", 450.0
            ),
            "http://ok.example.com/seg.ts": HttpSample(
                200, "http://ok.example.com/seg.ts", "video/mp2t", b"\x47" * 512, 20.0
            ),
            "http://ok.example.com/hunan.ts": HttpSample(
                200, "http://ok.example.com/hunan.ts", "video/mp2t", b"\x47" * 1024, 60.0
            ),
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sources_path = tmp_path / "sources.json"
            settings_path = tmp_path / "settings.json"
            state_path = tmp_path / "state.json"
            output_dir = tmp_path / "dist"

            sources_path.write_text(
                json.dumps(
                    {
                        "sources": [
                            {"name": "mock-m3u", "url": "https://upstream.example.com/list.m3u", "format": "m3u"}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            settings_path.write_text(
                json.dumps({"min_valid_streams_to_publish": 2, "max_streams_per_channel": 5}),
                encoding="utf-8",
            )

            with patch(
                "iptv_checker.pipeline.AsyncHttpClient",
                side_effect=lambda **kw: MockAsyncHttpClient(routes, **kw),
            ):
                summary = asyncio.run(
                    run_pipeline(
                        sources_path=sources_path,
                        settings_path=settings_path,
                        state_path=state_path,
                        output_dir=output_dir,
                        live_base_url_override="https://raw.githubusercontent.com/user/repo/main/dist",
                    )
                )

            self.assertTrue(summary.published)
            self.assertEqual(summary.healthy_urls, 3)
            self.assertEqual(summary.output_channels, 2)
            self.assertEqual(summary.output_streams, 3)

            live_txt = (output_dir / "live.txt").read_text(encoding="utf-8")
            self.assertIn("央视频道,#genre#", live_txt)
            self.assertIn("卫视频道,#genre#", live_txt)
            # Fast stream must be ranked before slow stream for CCTV1
            self.assertLess(
                live_txt.index("cctv1_fast.m3u8"),
                live_txt.index("cctv1_slow.m3u8"),
            )

            live_m3u = (output_dir / "live.m3u").read_text(encoding="utf-8")
            self.assertIn('#EXTM3U x-tvg-url="', live_m3u)
            self.assertIn('group-title="央视频道"', live_m3u)

            tvbox_cfg = json.loads((output_dir / "tvbox.json").read_text(encoding="utf-8"))
            self.assertEqual(
                tvbox_cfg["lives"][0]["url"],
                "https://raw.githubusercontent.com/user/repo/main/dist/live.txt",
            )

            # Verify safety guard aborts overwriting live.txt when valid streams < threshold
            settings_path.write_text(json.dumps({"min_valid_streams_to_publish": 10}), encoding="utf-8")
            with patch(
                "iptv_checker.pipeline.AsyncHttpClient",
                side_effect=lambda **kw: MockAsyncHttpClient(routes, **kw),
            ):
                summary2 = asyncio.run(
                    run_pipeline(
                        sources_path=sources_path,
                        settings_path=settings_path,
                        state_path=state_path,
                        output_dir=output_dir,
                    )
                )
            self.assertFalse(summary2.published)
            self.assertIsNotNone(summary2.abort_reason)
            # Previous live.txt should remain intact
            self.assertEqual((output_dir / "live.txt").read_text(encoding="utf-8"), live_txt)

    def test_ipv6_passthrough_prioritized_ahead_of_ipv4(self) -> None:
        ipv6_m3u = """#EXTM3U
#EXTINF:-1 group-title="央视",CCTV1
http://[2409:8087:2001:20:2800:0:df6e:eb25]/ott.mobaibox.com/PLTV/3/224/3221228197/index.m3u8
"""
        ipv4_m3u = """#EXTM3U
#EXTINF:-1 group-title="央视",CCTV1
http://ok.example.com/cctv1_v4.m3u8
"""
        routes = {
            "https://upstream.example.com/ipv6.m3u": HttpSample(
                200, "https://upstream.example.com/ipv6.m3u", "text/plain", ipv6_m3u.encode("utf-8"), 15.0
            ),
            "https://upstream.example.com/ipv4.m3u": HttpSample(
                200, "https://upstream.example.com/ipv4.m3u", "text/plain", ipv4_m3u.encode("utf-8"), 15.0
            ),
            "http://ok.example.com/cctv1_v4.m3u8": HttpSample(
                200, "http://ok.example.com/cctv1_v4.m3u8", "application/vnd.apple.mpegurl", b"#EXTM3U\n#EXTINF:4,\nseg.ts\n", 40.0
            ),
            "http://ok.example.com/seg.ts": HttpSample(
                200, "http://ok.example.com/seg.ts", "video/mp2t", b"\x47" * 512, 20.0
            ),
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sources_path = tmp_path / "sources.json"
            settings_path = tmp_path / "settings.json"
            state_path = tmp_path / "state.json"
            output_dir = tmp_path / "dist"

            sources_path.write_text(
                json.dumps(
                    {
                        "sources": [
                            {"name": "v6", "url": "https://upstream.example.com/ipv6.m3u", "priority": 5, "skip_probe": True},
                            {"name": "v4", "url": "https://upstream.example.com/ipv4.m3u", "priority": 10},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            settings_path.write_text(
                json.dumps({"allow_ipv6": False, "min_valid_streams_to_publish": 1, "max_ipv6_streams_per_channel": 3}),
                encoding="utf-8",
            )

            with patch(
                "iptv_checker.pipeline.AsyncHttpClient",
                side_effect=lambda **kw: MockAsyncHttpClient(routes, **kw),
            ):
                summary = asyncio.run(
                    run_pipeline(
                        sources_path=sources_path,
                        settings_path=settings_path,
                        state_path=state_path,
                        output_dir=output_dir,
                    )
                )

            self.assertTrue(summary.published)
            self.assertEqual(summary.ipv6_passthrough_urls, 1)
            self.assertEqual(summary.healthy_urls, 1)
            live_txt = (output_dir / "live.txt").read_text(encoding="utf-8")
            self.assertLess(live_txt.index("[2409:8087"), live_txt.index("cctv1_v4.m3u8"))


if __name__ == "__main__":
    unittest.main()
