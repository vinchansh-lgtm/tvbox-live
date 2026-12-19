from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

from .config import Settings

# Patterns stripped from raw channel names to normalize duplicates
_NOISE_PATTERNS = [
    re.compile(r"\[[^\]]*\]"),
    re.compile(r"\([^\)]*\)"),
    re.compile(r"（[^）]*）"),
    re.compile(r"【[^】]*】"),
    re.compile(r"(?i)\b(uhd|fhd|hd|sd|4k|8k|1080p|720p|50fps|60fps|hevc|h265|h264|ipv6|ipv4)\b"),
    re.compile(r"(超高清|超清|高清|标清|蓝光|原画|流畅|备用|测试|直播|频道$)"),
]

_CCTV_PATTERN = re.compile(
    r"(?i)^(?:cctv|中央(?:电视台)?|央视)[\s\-_]*0*(\d{1,2})(\+|plus)?.*$"
)

_CCTV_NAMED_MAP = {
    "风云剧场": "CCTV风云剧场",
    "第一剧场": "CCTV第一剧场",
    "怀旧剧场": "CCTV怀旧剧场",
    "世界地理": "CCTV世界地理",
    "风云音乐": "CCTV风云音乐",
    "风云足球": "CCTV风云足球",
    "兵器科技": "CCTV兵器科技",
    "文化精品": "CCTV文化精品",
    "央视台球": "CCTV央视台球",
    "高尔夫网球": "CCTV高尔夫网球",
    "电视指南": "CCTV电视指南",
    "女性时尚": "CCTV女性时尚",
}

_WEISHI_HINTS = (
    "卫视",
)

_HK_TW_HINTS = (
    "凤凰",
    "phoenix",
    "翡翠",
    "明珠",
    "无线",
    "tvb",
    "tvbs",
    "香港",
    "澳门",
    "澳视",
    "澳亚",
    "莲花",
    "tdm",
    "macau",
    "中视",
    "华视",
    "台视",
    "民视",
    "公视",
    "东森",
    "三立",
    "纬来",
    "中天",
    "年代",
    "八大",
    "非凡",
    "寰宇",
    "大爱",
    "龙华",
    "美亚",
    "星空",
    "now",
    "viu",
    "hoy",
    "rthk",
    "ttv",
    "ctv",
    "cts",
    "ftv",
    "pts",
    "cti",
    "ebc",
    "ettv",
)

_SPORTS_HINTS = ("体育", "足球", "篮球", "高尔夫", "网球", "台球", "五星体育", "劲爆体育", "espn", "nba")
_KIDS_HINTS = ("少儿", "卡通", "动漫", "动画", "炫动", "金鹰", "优漫", "卡酷", "哈哈")
_DOC_HINTS = ("纪录", "纪实", "地理", "探索", "discovery", "科教", "人文")
_MOVIE_HINTS = ("影视", "电影", "剧场", "影院", "轮播", "newtv", "ihot", "chc", "爱上4k")


def is_valid_stream_url(url: str, allow_ipv6: bool = True) -> bool:
    """Validate scheme and filter out private/loopback or disallowed IPv6 URLs."""
    url = url.strip()
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = parsed.hostname
    if not host:
        return False
    if host.lower() in ("localhost",):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast:
            return False
        if ip.version == 6 and not allow_ipv6:
            return False
    except ValueError:
        # Domain name
        if "." not in host:
            return False
    return True


def is_blacklisted(raw_name: str, group: str, settings: Settings) -> bool:
    haystack = f"{raw_name} {group}".lower()
    for kw in settings.blacklist_keywords:
        if kw and kw.lower() in haystack:
            return True
    return False


def normalize_channel_name(raw_name: str, aliases: dict[str, str] | None = None) -> str:
    """Clean and canonicalize channel names for accurate deduplication."""
    name = raw_name.strip()
    if not name:
        return ""

    if aliases and name in aliases:
        return aliases[name]

    # Direct match for named CCTV specialty channels before stripping
    upper_compact = re.sub(r"[\s\-_]+", "", name).upper()
    for key, canonical in _CCTV_NAMED_MAP.items():
        if key in name:
            return canonical

    # Normalize numbered CCTV channels (CCTV-01 综合 -> CCTV1, CCTV-5+ -> CCTV5+)
    m = _CCTV_PATTERN.match(name)
    if m:
        num = int(m.group(1))
        plus = "+" if m.group(2) else ""
        if 1 <= num <= 17:
            return f"CCTV{num}{plus}"

    # Strip noise tokens
    cleaned = name
    for pattern in _NOISE_PATTERNS:
        cleaned = pattern.sub("", cleaned)

    cleaned = re.sub(r"[\s\-_]+", " ", cleaned).strip()
    if not cleaned:
        cleaned = name.strip()

    # Re-check CCTV after stripping noise (e.g. "[HD] CCTV-6 电影")
    m = _CCTV_PATTERN.match(cleaned)
    if m:
        num = int(m.group(1))
        plus = "+" if m.group(2) else ""
        if 1 <= num <= 17:
            return f"CCTV{num}{plus}"

    # Compact spaces inside CJK names (e.g. "湖南 卫视" -> "湖南卫视")
    if re.search(r"[\u4e00-\u9fff]", cleaned):
        cleaned = re.sub(r"\s+", "", cleaned)

    # Check alias map again on cleaned name
    if aliases:
        if cleaned in aliases:
            return aliases[cleaned]
        if upper_compact in aliases:
            return aliases[upper_compact]

    return cleaned


def classify_channel(name: str, raw_group: str = "") -> str:
    """Assign a normalized channel into a clean TVBox category."""
    low_name = name.lower()
    low_group = raw_group.lower()

    if low_name.startswith("cctv") or "央视" in low_name or "cgtn" in low_name:
        return "央视频道"
    if any(h in low_name for h in _WEISHI_HINTS) and "凤凰" not in low_name:
        return "卫视频道"
    if any(h in low_name for h in _HK_TW_HINTS) or any(
        k in low_group for k in ("港澳", "台湾", "港台", "香港")
    ):
        return "港澳台频道"
    if any(h in low_name for h in _SPORTS_HINTS) or "体育" in low_group:
        return "体育频道"
    if any(h in low_name for h in _KIDS_HINTS) or "少儿" in low_group or "动画" in low_group:
        return "少儿动画"
    if any(h in low_name for h in _DOC_HINTS) or "纪录" in low_group:
        return "纪录科教"
    if any(h in low_name for h in _MOVIE_HINTS) or any(
        k in low_group for k in ("影视", "电影", "轮播", "剧场")
    ):
        return "影视轮播"
    if any(k in low_group for k in ("地方", "省", "市")):
        return "地方频道"
    if raw_group.strip() in ("央视频道", "卫视频道", "港澳台频道", "影视轮播", "体育频道", "少儿动画", "纪录科教", "地方频道"):
        return raw_group.strip()
    return "其他频道"


def channel_sort_key(name: str) -> tuple[int, int, str]:
    """Natural sort key: CCTV1..CCTV17 in numeric order, then alphabetical."""
    m = re.match(r"^CCTV(\d+)(\+?)$", name)
    if m:
        return (0, int(m.group(1)) * 2 + (1 if m.group(2) else 0), name)
    if name.startswith("CCTV"):
        return (1, 0, name)
    return (2, 0, name)
