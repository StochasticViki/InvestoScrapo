"""CLI entrypoint for the NIFTY 500 Screener: `py -m features.nifty500_screener`."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from features.nifty500_screener.filters import (
    ADXFilter,
    AscendingTriangleFilter,
    BaseFilter,
    EMACross200Filter,
    ExcludeSymbolsFilter,
    FilterPipeline,
    IncludeSymbolsFilter,
    IndustryFilter,
    MACDBullishFilter,
    MinHistoryFilter,
    PriceRangeFilter,
    SMATrendFilter,
    SeriesFilter,
    SymmetricalTriangleFilter,
    ThinlyTradedFilter,
    VolatilityFilter,
)
from features.nifty500_screener.pipeline import (
    DEFAULT_LOOKBACK_DAYS,
    export_screener_csv_bytes,
    export_screener_excel_bytes,
    run_screener,
)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m features.nifty500_screener",
        description="Run the modular NIFTY 500 Screener against fresh NSE Indices constituents.",
    )
    parser.add_argument("--start", dest="start_date", help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", dest="end_date", help="End date (YYYY-MM-DD)")
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=DEFAULT_LOOKBACK_DAYS,
        help=f"Lookback calendar days when --start is omitted (default: {DEFAULT_LOOKBACK_DAYS})",
    )
    parser.add_argument("--batch-size", type=int, default=50, help="Tickers per yfinance batch")

    # Stage 1 pre-fetch universe filters
    parser.add_argument(
        "--include-non-eq",
        action="store_true",
        help="Include non-EQ series (e.g. RR REITs, BE) instead of EQ-only",
    )
    parser.add_argument("--industry", nargs="+", help="Filter by one or more Industry names")
    parser.add_argument("--symbols", nargs="+", help="Whitelist specific NSE symbols before fetching")
    parser.add_argument("--exclude", nargs="+", help="Exclude specific NSE symbols before fetching")

    # Stage 2 post-fetch technical & metric filters
    parser.add_argument(
        "--min-history",
        type=int,
        default=200,
        help="Minimum valid trading days required (default: 200)",
    )
    parser.add_argument("--min-price", type=float, help="Minimum LatestClose")
    parser.add_argument("--max-price", type=float, help="Maximum LatestClose")
    parser.add_argument(
        "--sma",
        choices=["bullish", "bearish"],
        help="Enable SMA 50/200 trend filter (bullish: Close > SMA50 > SMA200)",
    )
    parser.add_argument("--ema", action="store_true", help="Enable 9/21/200 EMA alignment filter")
    parser.add_argument("--macd", action="store_true", help="Enable MACD Line > Signal filter")
    parser.add_argument(
        "--macd-cross",
        action="store_true",
        help="Require fresh bullish MACD crossover on latest bar",
    )
    parser.add_argument("--adx", type=float, help="Minimum 14-period Wilder ADX (e.g. 20)")
    parser.add_argument("--di-plus", action="store_true", help="Require DI+ > DI- alongside --adx")
    parser.add_argument("--asc-tri", action="store_true", help="Enable Ascending Triangle filter")
    parser.add_argument("--sym-tri", action="store_true", help="Enable Symmetrical Triangle filter")
    parser.add_argument(
        "--tri-mode",
        choices=["bar_diff", "swing_regression"],
        default="bar_diff",
        help="Triangle pattern detection mode (default: bar_diff)",
    )
    parser.add_argument("--min-vol", type=float, help="Minimum annualized volatility (%%)")
    parser.add_argument("--max-vol", type=float, help="Maximum annualized volatility (%%)")
    parser.add_argument(
        "--min-avg-vol",
        type=float,
        help="Require 20-day average volume >= threshold (liquid filter)",
    )
    parser.add_argument("--out", help="Optional output file (.xlsx or .csv)")
    return parser


def build_pipeline_from_args(args: argparse.Namespace) -> FilterPipeline:
    pre: list[BaseFilter] = []
    if not args.include_non_eq:
        pre.append(SeriesFilter(("EQ",)))
    if args.industry:
        pre.append(IndustryFilter(args.industry))
    if args.symbols:
        pre.append(IncludeSymbolsFilter(args.symbols))
    if args.exclude:
        pre.append(ExcludeSymbolsFilter(args.exclude))

    post: list[BaseFilter] = []
    if args.min_history > 0:
        post.append(MinHistoryFilter(args.min_history))
    if args.min_price is not None or args.max_price is not None:
        post.append(PriceRangeFilter(args.min_price, args.max_price))
    if args.sma:
        post.append(SMATrendFilter(mode=args.sma))
    if args.ema:
        post.append(EMACross200Filter())
    if args.macd or args.macd_cross:
        post.append(MACDBullishFilter(require_fresh_cross=args.macd_cross))
    if args.adx is not None:
        post.append(ADXFilter(min_adx=args.adx, require_di_plus_gt_minus=args.di_plus))
    if args.asc_tri:
        post.append(AscendingTriangleFilter(mode=args.tri_mode))
    if args.sym_tri:
        post.append(SymmetricalTriangleFilter(mode=args.tri_mode))
    if args.min_vol is not None or args.max_vol is not None:
        post.append(VolatilityFilter(args.min_vol, args.max_vol))
    if args.min_avg_vol is not None:
        post.append(ThinlyTradedFilter(min_avg_volume=args.min_avg_vol))

    return FilterPipeline(pre_fetch_filters=pre, post_fetch_filters=post)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    pipeline = build_pipeline_from_args(args)

    def _cli_progress(done: int, total: int, msg: str) -> None:
        print(f"[{done}/{total}] {msg}", file=sys.stderr)

    result = run_screener(
        pipeline=pipeline,
        start_date=args.start_date,
        end_date=args.end_date,
        lookback_days=args.lookback_days,
        batch_size=args.batch_size,
        min_sparse_days=args.min_history,
        progress_cb=_cli_progress,
    )

    print("\n=== Funnel Diagnostics ===")
    for step in result.funnel:
        print(f"  [{step.stage}] {step.name}: {step.before_count} -> {step.after_count} ({step.description})")

    print(f"\nPassed: {len(result.screened_df)} / {len(result.constituents)} constituents")
    if not result.screened_df.empty:
        preview_cols = [
            c
            for c in ("Symbol", "Company Name", "Industry", "LatestClose", "SMA_50", "SMA_200", "ADX")
            if c in result.screened_df.columns
        ]
        print(result.screened_df[preview_cols].to_string(index=False))

    if args.out:
        out_path = Path(args.out)
        if out_path.suffix.lower() == ".csv":
            out_path.write_bytes(export_screener_csv_bytes(result))
        else:
            out_path.write_bytes(export_screener_excel_bytes(result))
        print(f"\nSaved output to {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
