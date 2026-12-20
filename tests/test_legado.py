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
from legado_checker.config import LegadoSettings
from legado_checker.filter import (
    canonicalize_source_url,
    deduplicate_book_sources,
    is_mainland_web_novel_source,
    parse_legado_json,
)
from legado_checker.generator import build_legado_payload, prioritize_hot_explore_tabs
from legado_checker.models import BookSourceEntry, LegadoUpstream, RankedBookSource
from legado_checker.pipeline import run_legado_pipeline
from legado_checker.prober import BookSourceProber, build_simple_search_url


def _make_raw_source(
    *,
    name: str = "笔趣阁网文",
    url: str = "https://www.biquge.example.com",
    group: str = "小说",
    src_type: int = 0,
    search_url: str = "/search.php?q={{key}}",
    enabled: bool = True,
    login_url: str = "",
) -> dict:
    return {
        "bookSourceName": name,
        "bookSourceUrl": url,
        "bookSourceGroup": group,
        "bookSourceType": src_type,
        "enabled": enabled,
        "loginUrl": login_url,
        "searchUrl": search_url,
        "ruleSearch": {"bookList": ".list li", "name": "a@text"},
        "ruleContent": {"content": "#content@html"},
    }


class MockLegadoHttpClient:
    def __init__(self, routes: dict[str, HttpSample], **kwargs) -> None:
        self.routes = routes

    async def __aenter__(self) -> MockLegadoHttpClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def fetch_text(self, url: str, *, headers=None, timeout=None, max_bytes=20 * 1024 * 1024) -> str:
        sample = await self.fetch_sample(url, max_bytes=max_bytes)
        if sample.status_code != 200:
            raise RuntimeError(f"HTTP {sample.status_code}")
        return sample.body.decode("utf-8")

    async def fetch_sample(self, url: str, *, max_bytes: int = 32768, headers=None, timeout=None) -> HttpSample:
        if url not in self.routes:
            return HttpSample(404, url, "text/html", b"not found", 15.0)
        return self.routes[url]


class TestLegadoChecker(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = LegadoSettings()

    def test_filter_mainland_web_novels_only(self) -> None:
        self.assertTrue(is_mainland_web_novel_source(_make_raw_source(), self.settings))
        # Reject comic / audio
        self.assertFalse(is_mainland_web_novel_source(_make_raw_source(src_type=2), self.settings))
        self.assertFalse(is_mainland_web_novel_source(_make_raw_source(src_type=1), self.settings))
        # Reject blacklisted groups/names
        self.assertFalse(
            is_mainland_web_novel_source(_make_raw_source(name="某日轻小说站", group="轻小说"), self.settings)
        )
        self.assertFalse(
            is_mainland_web_novel_source(_make_raw_source(name="已失效书源"), self.settings)
        )
        # Reject login-required sources
        self.assertFalse(
            is_mainland_web_novel_source(
                _make_raw_source(login_url="https://www.biquge.example.com/login"),
                self.settings,
            )
        )
        # Reject non-Chinese English-only sites
        self.assertFalse(
            is_mainland_web_novel_source(
                _make_raw_source(name="RoyalRoad", group="English"),
                self.settings,
            )
        )

    def test_canonicalize_and_deduplicate(self) -> None:
        self.assertEqual(
            canonicalize_source_url("https://www.a.example.com/#tag"),
            "https://www.a.example.com",
        )
        self.assertEqual(canonicalize_source_url("http://127.0.0.1:8080"), "")

        up_high = LegadoUpstream(name="high", url="https://u1.example.com/s.json", priority=10)
        up_low = LegadoUpstream(name="low", url="https://u2.example.com/s.json", priority=30)

        _, e1 = parse_legado_json(
            json.dumps([_make_raw_source(name="起点精选", url="https://novel.example.com/")]),
            up_high,
            self.settings,
        )
        _, e2 = parse_legado_json(
            json.dumps([_make_raw_source(name="起点旧版", url="https://novel.example.com")]),
            up_low,
            self.settings,
        )
        dedup = deduplicate_book_sources(e2 + e1)
        self.assertEqual(len(dedup), 1)
        self.assertEqual(dedup["https://novel.example.com"].name, "起点精选")

    def test_search_url_builder_and_prober(self) -> None:
        up = LegadoUpstream(name="u", url="https://u.example.com/s.json")
        _, entries = parse_legado_json(
            json.dumps(
                [
                    _make_raw_source(name="正常站", url="https://ok.example.com", search_url="/search?q={{key}}"),
                    _make_raw_source(
                        name="POST站",
                        url="https://post.example.com",
                        search_url='/search,{"method":"POST","body":"key={{key}}"}',
                    ),
                    _make_raw_source(name="CF拦截站", url="https://cf.example.com"),
                ]
            ),
            up,
            self.settings,
        )

        self.assertIsNotNone(build_simple_search_url(entries[0], "斗破苍穹"))
        self.assertIsNone(build_simple_search_url(entries[1], "斗破苍穹"))

        ok_html = ("<html><head><title>小说网</title></head><body>" + "网文小说内容" * 40 + "</body></html>").encode(
            "utf-8"
        )
        cf_html = (
            "<html><head><title>Just a moment...</title></head><body>Checking your browser before accessing"
            + " " * 300
            + "</body></html>"
        ).encode("utf-8")

        search_url = build_simple_search_url(entries[0], self.settings.search_test_keyword)
        assert search_url is not None
        routes = {
            "https://ok.example.com": HttpSample(200, "https://ok.example.com", "text/html", ok_html, 80.0),
            search_url: HttpSample(200, search_url, "text/html", ok_html, 120.0),
            "https://post.example.com": HttpSample(200, "https://post.example.com", "text/html", ok_html, 50.0),
            "https://cf.example.com": HttpSample(200, "https://cf.example.com", "text/html", cf_html, 30.0),
        }

        prober = BookSourceProber(MockLegadoHttpClient(routes), self.settings)  # type: ignore[arg-type]
        results = asyncio.run(prober.probe_many(entries))

        self.assertTrue(results["https://ok.example.com"].ok)
        self.assertEqual(results["https://ok.example.com"].stream_type, "L2")
        self.assertTrue(results["https://post.example.com"].ok)
        self.assertEqual(results["https://post.example.com"].stream_type, "L1")
        self.assertFalse(results["https://cf.example.com"].ok)
        self.assertIn("blocked:", results["https://cf.example.com"].error)

    def test_legado_pipeline_e2e(self) -> None:
        ok_html = ("<html><head><title>小说网</title></head><body>" + "网文章节" * 50 + "</body></html>").encode(
            "utf-8"
        )
        upstream_payload = json.dumps(
            [
                _make_raw_source(name="极速笔趣阁", url="https://fast.example.com", search_url='/s,{"method":"POST"}'),
                _make_raw_source(name="慢速小说网", url="https://slow.example.com", search_url='/s,{"method":"POST"}'),
                _make_raw_source(name="失效站点", url="https://dead.example.com", search_url='/s,{"method":"POST"}'),
            ],
            ensure_ascii=False,
        )
        routes = {
            "https://upstream.example.com/books.json": HttpSample(
                200, "https://upstream.example.com/books.json", "application/json", upstream_payload.encode("utf-8"), 20.0
            ),
            "https://fast.example.com": HttpSample(200, "https://fast.example.com", "text/html", ok_html, 40.0),
            "https://slow.example.com": HttpSample(200, "https://slow.example.com", "text/html", ok_html, 900.0),
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sources_path = tmp_path / "legado_sources.json"
            settings_path = tmp_path / "legado_settings.json"
            state_path = tmp_path / "legado_state.json"
            output_dir = tmp_path / "dist_legado"

            sources_path.write_text(
                json.dumps({"sources": [{"name": "mock", "url": "https://upstream.example.com/books.json"}]}),
                encoding="utf-8",
            )
            settings_path.write_text(
                json.dumps({"min_valid_sources_to_publish": 2, "top_sources_limit": 1}),
                encoding="utf-8",
            )

            with patch(
                "legado_checker.pipeline.AsyncHttpClient",
                side_effect=lambda **kw: MockLegadoHttpClient(routes, **kw),
            ):
                summary = asyncio.run(
                    run_legado_pipeline(
                        sources_path=sources_path,
                        settings_path=settings_path,
                        state_path=state_path,
                        output_dir=output_dir,
                    )
                )

            self.assertTrue(summary.published)
            self.assertEqual(summary.healthy_sources, 2)
            self.assertEqual(summary.top_sources, 1)

            all_sources = json.loads((output_dir / "book_sources.json").read_text(encoding="utf-8"))
            top_sources = json.loads((output_dir / "book_sources_top.json").read_text(encoding="utf-8"))
            self.assertEqual(len(all_sources), 2)
            self.assertEqual(len(top_sources), 1)
            # Fast source ranked #1 with customOrder=1 and group tag added
            self.assertEqual(all_sources[0]["bookSourceName"], "极速笔趣阁")
            self.assertEqual(all_sources[0]["customOrder"], 1)
            self.assertIn("精选网文", all_sources[0]["bookSourceGroup"])
            self.assertEqual(top_sources[0]["bookSourceName"], "极速笔趣阁")

    def test_hot_recommend_priority_and_explore_reordering(self) -> None:
        reordered = prioritize_hot_explore_tabs(
            "玄幻::/xh.html\n都市::/ds.html\n热门排行::/hot.html\n最近更新::/new.html"
        )
        self.assertTrue(reordered.startswith("热门排行::/hot.html\n最近更新::/new.html"))

        # Hot-recommendation explore source must rank ahead of faster search-only source
        fast_search_only = RankedBookSource(
            entry=BookSourceEntry(
                canonical_url="https://fast.example.com",
                name="仅搜索快源",
                group="网文",
                raw=_make_raw_source(name="仅搜索快源", url="https://fast.example.com"),
                source_name="u",
            ),
            latency_ms=50.0,
            score=99.0,
        )
        hot_raw = _make_raw_source(name="热门榜书源", url="https://hot.example.com")
        hot_raw["exploreUrl"] = "玄幻::/1.html\n人气热门榜::/hot.html\n完本推荐::/done.html"
        hot_explore = RankedBookSource(
            entry=BookSourceEntry(
                canonical_url="https://hot.example.com",
                name="热门榜书源",
                group="网文",
                raw=hot_raw,
                source_name="u",
            ),
            latency_ms=300.0,
            score=95.0,
        )

        payload = build_legado_payload([fast_search_only, hot_explore], self.settings)
        self.assertEqual(payload[0]["bookSourceName"], "热门榜书源")
        self.assertTrue(payload[0]["enabledExplore"])
        self.assertIn("热门发现", payload[0]["bookSourceGroup"])
        self.assertTrue(payload[0]["exploreUrl"].startswith("人气热门榜::/hot.html"))


if __name__ == "__main__":
    unittest.main()
