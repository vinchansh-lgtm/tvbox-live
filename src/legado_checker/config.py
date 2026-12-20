from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import LegadoUpstream

DEFAULT_LEGADO_BLACKLIST = [
    "失效",
    "停更",
    "已废",
    "弃用",
    "报错",
    "听书",
    "有声",
    "音频",
    "播客",
    "漫画",
    "漫番",
    "图片",
    "图集",
    "视频",
    "影视",
    "轻小说",
    "日轻",
    "外文",
    "英文",
    "18+",
    "r18",
    "成人",
    "里番",
    "肉文",
    "h文",
    "色情",
    "禁书",
    "po18",
    "海棠",
    "付费",
    "卡密",
    "需登录",
    "登录",
    "vip",
    "测试源",
    "教程",
    "公告",
    "说明",
]


@dataclass
class LegadoSettings:
    concurrency: int = 80
    connect_timeout_sec: float = 3.5
    read_timeout_sec: float = 4.0
    probe_timeout_sec: float = 8.0
    fetch_timeout_sec: float = 20.0
    max_probe_sources: int = 1200
    top_sources_limit: int = 100
    verify_search_url: bool = True
    search_test_keyword: str = "斗破苍穹"
    require_chinese_name: bool = True
    circuit_breaker_failures: int = 3
    cooldown_hours: int = 24
    stale_days: int = 14
    min_valid_sources_to_publish: int = 10
    default_group_tag: str = "精选网文"
    user_agent: str = (
        "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
    )
    blacklist_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_LEGADO_BLACKLIST))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LegadoSettings:
        d = cls()
        return cls(
            concurrency=int(data.get("concurrency", d.concurrency)),
            connect_timeout_sec=float(data.get("connect_timeout_sec", d.connect_timeout_sec)),
            read_timeout_sec=float(data.get("read_timeout_sec", d.read_timeout_sec)),
            probe_timeout_sec=float(data.get("probe_timeout_sec", d.probe_timeout_sec)),
            fetch_timeout_sec=float(data.get("fetch_timeout_sec", d.fetch_timeout_sec)),
            max_probe_sources=int(data.get("max_probe_sources", d.max_probe_sources)),
            top_sources_limit=int(data.get("top_sources_limit", d.top_sources_limit)),
            verify_search_url=bool(data.get("verify_search_url", d.verify_search_url)),
            search_test_keyword=str(data.get("search_test_keyword", d.search_test_keyword)),
            require_chinese_name=bool(data.get("require_chinese_name", d.require_chinese_name)),
            circuit_breaker_failures=int(
                data.get("circuit_breaker_failures", d.circuit_breaker_failures)
            ),
            cooldown_hours=int(data.get("cooldown_hours", d.cooldown_hours)),
            stale_days=int(data.get("stale_days", d.stale_days)),
            min_valid_sources_to_publish=int(
                data.get("min_valid_sources_to_publish", d.min_valid_sources_to_publish)
            ),
            default_group_tag=str(data.get("default_group_tag", d.default_group_tag)),
            user_agent=str(data.get("user_agent", d.user_agent)),
            blacklist_keywords=list(data.get("blacklist_keywords", d.blacklist_keywords)),
        )


def load_legado_settings(path: Path) -> LegadoSettings:
    if not path.exists():
        return LegadoSettings()
    return LegadoSettings.from_dict(json.loads(path.read_text(encoding="utf-8")))


def load_legado_sources(path: Path) -> list[LegadoUpstream]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("sources", []) if isinstance(raw, dict) else raw
    upstreams: list[LegadoUpstream] = []
    for item in items:
        if not item.get("enabled", True):
            continue
        url = str(item.get("url", "")).strip()
        if not url:
            continue
        upstreams.append(
            LegadoUpstream(
                name=str(item.get("name", url)),
                url=url,
                enabled=True,
                priority=int(item.get("priority", 100)),
                headers=dict(item.get("headers", {})),
            )
        )
    return upstreams
