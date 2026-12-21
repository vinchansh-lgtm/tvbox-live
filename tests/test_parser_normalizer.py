from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from iptv_checker.config import Settings
from iptv_checker.models import UpstreamSource
from iptv_checker.normalizer import (
    channel_sort_key,
    classify_channel,
    host_priority_tier,
    is_valid_stream_url,
    normalize_channel_name,
)
from iptv_checker.parser import parse_playlist


class TestParserAndNormalizer(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            channel_aliases={"中央一套": "CCTV1", "凤凰中文": "凤凰卫视中文台"}
        )
        self.source = UpstreamSource(name="demo", url="https://example.com/list.m3u", priority=10)

    def test_normalize_channel_names(self) -> None:
        self.assertEqual(normalize_channel_name("CCTV-01 综合 [HD]"), "CCTV1")
        self.assertEqual(normalize_channel_name("CCTV-5+ 体育赛事 1080P"), "CCTV5+")
        self.assertEqual(normalize_channel_name("中央一套", self.settings.channel_aliases), "CCTV1")
        self.assertEqual(normalize_channel_name("湖南卫视 (4K 高清)"), "湖南卫视")
        self.assertEqual(normalize_channel_name("CCTV风云剧场HD"), "CCTV风云剧场")
        self.assertEqual(normalize_channel_name("CCTV Storm Football"), "CCTV风云足球")
        self.assertEqual(normalize_channel_name("Hunan Satellite TV (1080p)"), "湖南卫视")
        self.assertEqual(normalize_channel_name("Dragon TV"), "东方卫视")

    def test_classify_channel(self) -> None:
        self.assertEqual(classify_channel("CCTV1"), "央视频道")
        self.assertEqual(classify_channel("湖南卫视"), "卫视频道")
        self.assertEqual(classify_channel("凤凰卫视中文台"), "港澳台频道")
        self.assertEqual(classify_channel("五星体育"), "体育频道")

    def test_url_validation(self) -> None:
        self.assertTrue(is_valid_stream_url("http://stream.example.com/live.m3u8"))
        self.assertTrue(is_valid_stream_url("https://[2409:8087::1]/live.m3u8", allow_ipv6=True))
        self.assertFalse(is_valid_stream_url("https://[2409:8087::1]/live.m3u8", allow_ipv6=False))
        self.assertFalse(is_valid_stream_url("http://127.0.0.1:8080/live.m3u8"))
        self.assertFalse(is_valid_stream_url("http://192.168.1.2/live.m3u8"))
        self.assertFalse(is_valid_stream_url("rtmp://example.com/live"))
        self.assertFalse(is_valid_stream_url("http://player.cntv.cn/standard/live.swf?id=1"))
        self.assertFalse(is_valid_stream_url("https://piccpndali.v.myalicdn.com/audio/cctv10_2.m3u8"))

    def test_parse_m3u(self) -> None:
        m3u = """#EXTM3U
#EXTINF:-1 tvg-id="1" tvg-name="CCTV1" tvg-logo="https://example.com/1.png" group-title="央视",CCTV-01 综合 [HD]
http://a.example.com/cctv1.m3u8
#EXTINF:-1 group-title="购物",某购物频道
http://a.example.com/shop.m3u8
#EXTINF:-1 group-title="卫视",湖南卫视 4K
http://a.example.com/hunan.m3u8
"""
        entries = parse_playlist(m3u, self.source, self.settings)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].name, "CCTV1")
        self.assertEqual(entries[0].group, "央视频道")
        self.assertEqual(entries[0].tvg_logo, "https://example.com/1.png")
        self.assertEqual(entries[1].name, "湖南卫视")
        self.assertEqual(entries[1].group, "卫视频道")

    def test_parse_tvbox_txt_with_multi_url(self) -> None:
        txt = """央视频道,#genre#
CCTV-1综合,http://a.example.com/1.m3u8$高清#http://b.example.com/1.m3u8
测试频道,http://a.example.com/test.m3u8
"""
        entries = parse_playlist(txt, self.source, self.settings)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].url, "http://a.example.com/1.m3u8")
        self.assertEqual(entries[1].url, "http://b.example.com/1.m3u8")
        self.assertEqual(entries[0].name, "CCTV1")

    def test_channel_natural_sort(self) -> None:
        names = ["CCTV10", "CCTV2", "CCTV5+", "CCTV5", "CCTV1"]
        self.assertEqual(sorted(names, key=channel_sort_key), ["CCTV1", "CCTV2", "CCTV5", "CCTV5+", "CCTV10"])

    def test_default_group_for_hk_tw_source(self) -> None:
        hk_source = UpstreamSource(
            name="iptv-org-hk",
            url="https://example.com/hk.m3u",
            default_group="港澳台频道",
        )
        m3u = """#EXTM3U
#EXTINF:-1 group-title="News",Sample Local News
http://hk.example.com/news.m3u8
"""
        entries = parse_playlist(m3u, hk_source, self.settings)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].group, "港澳台频道")

    def test_host_priority_tier_and_blocked_hosts(self) -> None:
        settings = Settings(
            prefer_china_direct=True,
            preferred_hosts=["180.154.73.87"],
            deprioritized_hosts=["192.151.150.154"],
            blocked_hosts=["2409:8087:8:21::18"],
        )
        self.assertEqual(host_priority_tier("http://180.154.73.87:58888/rtp/233.18.204.188:5140", settings), 0)
        self.assertEqual(host_priority_tier("http://111.196.133.116:20000/rtp/239.3.1.54:4120", settings), 0)
        self.assertEqual(host_priority_tier("https://cdn.example.com/live.m3u8", settings), 1)
        self.assertEqual(host_priority_tier("http://192.151.150.154/live/cctv1hd.m3u8", settings), 2)

        m3u = """#EXTM3U
#EXTINF:-1 group-title="央视",CCTV1
http://[2409:8087:8:21::18]:6610/live.m3u8
#EXTINF:-1 group-title="央视",CCTV1
http://180.154.73.87:58888/rtp/233.18.204.188:5140
"""
        entries = parse_playlist(m3u, self.source, settings)
        self.assertEqual(len(entries), 1)
        self.assertIn("180.154.73.87", entries[0].url)


if __name__ == "__main__":
    unittest.main()
