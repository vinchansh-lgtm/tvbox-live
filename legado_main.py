from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from legado_checker.pipeline import run_legado_pipeline  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Legado (阅读) Mainland Web-Novel Book Source Aggregator & Health Checker"
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=ROOT / "config" / "legado_sources.json",
        help="Path to upstream Legado sources JSON config",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=ROOT / "config" / "legado_settings.json",
        help="Path to Legado settings JSON config",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=ROOT / "state" / "legado_health_state.json",
        help="Path to persisted health state JSON",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist" / "legado",
        help="Directory to write book_sources.json, book_sources_top.json, and status.json",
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
        run_legado_pipeline(
            sources_path=args.sources,
            settings_path=args.settings,
            state_path=args.state,
            output_dir=args.output,
            dry_run=args.dry_run,
        )
    )

    logging.info(
        "Legado Done | upstreams=%d/%d | raw=%d | filtered=%d | unique=%d | probed=%d | healthy=%d | top=%d | published=%s",
        summary.upstream_ok,
        summary.upstream_total,
        summary.raw_sources,
        summary.filtered_sources,
        summary.unique_sources,
        summary.probed_sources,
        summary.healthy_sources,
        summary.top_sources,
        summary.published,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
