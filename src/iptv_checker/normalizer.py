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
    "卫生健康": "CCTV卫生健康",
    "cctv storm theater": "CCTV风云剧场",
    "cctv the first theater": "CCTV第一剧场",
    "cctv nostalgia theater": "CCTV怀旧剧场",
    "cctv world geography": "CCTV世界地理",
    "cctv storm music": "CCTV风云音乐",
    "cctv storm football": "CCTV风云足球",
    "cctv weapon & technology": "CCTV兵器科技",
    "cctv culture of quality": "CCTV文化精品",
    "cctv billiards": "CCTV央视台球",
    "cctv golf & tennis": "CCTV高尔夫网球",
    "cctv women's fashion": "CCTV女性时尚",
    "cctv health": "CCTV卫生健康",
}

_ENGLISH_WEISHI_MAP = {
    "hunan satellite tv": "湖南卫视",
    "hunan tv": "湖南卫视",
    "zhejiang satellite tv": "浙江卫视",
    "zhejiang tv": "浙江卫视",
    "jiangsu satellite tv": "江苏卫视",
    "jiangsu tv": "江苏卫视",
    "dragon tv": "东方卫视",
    "shanghai dragon tv": "东方卫视",
    "beijing satellite tv": "北京卫视",
    "beijing tv": "北京卫视",
    "shenzhen satellite tv": "深圳卫视",
    "shenzhen tv": "深圳卫视",
    "guangdong satellite tv": "广东卫视",
    "guangdong tv": "广东卫视",
    "anhui satellite tv": "安徽卫视",
    "shandong satellite tv": "山东卫视",
    "sichuan satellite tv": "四川卫视",
    "tianjin satellite tv": "天津卫视",
    "hubei satellite tv": "湖北卫视",
    "henan satellite tv": "河南卫视",
    "hebei satellite tv": "河北卫视",
    "liaoning satellite tv": "辽宁卫视",
    "heilongjiang satellite tv": "黑龙江卫视",
    "jilin satellite tv": "吉林卫视",
    "jiangxi satellite tv": "江西卫视",
    "southeast tv": "东南卫视",
    "fujian southeast tv": "东南卫视",
    "guangxi satellite tv": "广西卫视",
    "yunnan satellite tv": "云南卫视",
    "guizhou satellite tv": "贵州卫视",
    "chongqing satellite tv": "重庆卫视",
    "shaanxi satellite tv": "陕西卫视",
    "shanxi satellite tv": "山西卫视",
    "gansu satellite tv": "甘肃卫视",
    "qinghai satellite tv": "青海卫视",
    "ningxia satellite tv": "宁夏卫视",
    "xinjiang satellite tv": "新疆卫视",
    "tibet satellite tv": "西藏卫视",
    "xizang satellite tv": "西藏卫视",
    "inner mongolia satellite tv": "内蒙古卫视",
    "hainan satellite tv": "海南卫视",
}

_WEISHI_HINTS = (
    "卫视",
    "satellite tv",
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


_CHINA_IPV4_PREFIXES = (
    "27.", "36.", "39.", "42.", "58.", "59.", "60.", "61.",
    "101.", "106.", "110.", "111.", "112.", "113.", "114.", "115.",
    "116.", "117.", "118.", "119.", "120.", "121.", "122.", "123.",
    "124.", "125.", "171.", "175.", "180.", "182.", "183.", "202.",
    "211.", "218.", "219.", "220.", "221.", "222.", "223.",
)


def extract_host(url: str) -> str:
    return (urlparse(url.strip()).hostname or "").lower()


def is_china_direct_url(url: str) -> bool:
    """Heuristic for domestic Chinese ISP direct/multicast-proxy streams (fast from mainland China)."""
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()
    if not host:
        return False
    if host.endswith(".cn"):
        return True
    if "/rtp/" in path or "/udp/" in path or "/tsfile/live/" in path:
        return True
    if host.startswith(_CHINA_IPV4_PREFIXES):
        return True
    return False


def host_priority_tier(url: str, settings: Settings) -> int:
    """Return routing tier: 0=preferred/China-direct, 1=normal, 2=deprioritized overseas relay."""
    host = extract_host(url)
    if host in {h.lower() for h in settings.preferred_hosts}:
        return 0
    if host in {h.lower() for h in settings.deprioritized_hosts}:
        return 2
    if settings.prefer_china_direct and is_china_direct_url(url):
        return 0
    return 1


def is_ipv6_url(url: str) -> bool:
    """Return True if the URL hostname is an explicit IPv6 literal."""
    parsed = urlparse(url.strip())
    host = parsed.hostname
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).version == 6
    except ValueError:
        return False


def is_valid_stream_url(url: str, allow_ipv6: bool = True) -> bool:
    """Validate scheme and filter out private/loopback, legacy Flash, or disallowed IPv6 URLs."""
    url = url.strip()
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    low_path = parsed.path.lower()
    if low_path.endswith(".swf") or "/audio/" in low_path:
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
    lower_name = name.lower()
    for key, canonical in _CCTV_NAMED_MAP.items():
        if key in lower_name:
            return canonical

    for key, canonical in _ENGLISH_WEISHI_MAP.items():
        if key in lower_name:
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
