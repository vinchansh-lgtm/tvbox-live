from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

# Allow running directly via `python3 main.py` without installing package
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from iptv_checker.pipeline import run_pipeline  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="IPTV Live Source Aggregator & Health Checker for TVBox"
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=ROOT / "config" / "sources.json",
        help="Path to upstream sources JSON config",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=ROOT / "config" / "settings.json",
        help="Path to settings JSON config",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=ROOT / "state" / "health_state.json",
        help="Path to persisted health state JSON",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist",
        help="Directory to write generated playlists and status.json",
    )
    parser.add_argument(
        "--live-base-url",
        type=str,
        default="",
        help="Optional public base URL for dist/ (e.g. GitHub Raw or Pages URL) used in tvbox.json",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run probing without writing output files or updating state",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    summary = asyncio.run(
        run_pipeline(
            sources_path=args.sources,
            settings_path=args.settings,
            state_path=args.state,
            output_dir=args.output,
            dry_run=args.dry_run,
            live_base_url_override=args.live_base_url,
        )
    )

    logging.info(
        "Done | upstreams=%d/%d | unique=%d | probed=%d | healthy=%d | output=%d channels (%d streams) | published=%s",
        summary.upstream_ok,
        summary.upstream_total,
        summary.unique_urls,
        summary.probed_urls,
        summary.healthy_urls,
        summary.output_channels,
        summary.output_streams,
        summary.published,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
