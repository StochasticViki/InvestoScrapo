"""End-to-end NIFTY 500 screener orchestrator and shared exporters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import io
from typing import Any, Callable

import pandas as pd

from features.nifty500_screener.adapter import FetchReport, fetch_nifty500_panel
from features.nifty500_screener.constituents import fetch_nifty500_constituents
from features.nifty500_screener.filters import (
    FilterPipeline,
    FilterStageStats,
    MinHistoryFilter,
    SeriesFilter,
)
from features.nifty500_screener.indicators import compute_screener_metrics

DEFAULT_LOOKBACK_DAYS = 730  # ~2 years so SMA_200/EMA_200 have ample warmup history


@dataclass
class ScreenerResult:
    """Complete output of a two-stage NIFTY 500 screener run."""

    constituents: pd.DataFrame
    pre_fetch_universe: pd.DataFrame
    screened_df: pd.DataFrame
    all_metrics_df: pd.DataFrame
    panel: pd.DataFrame
    fetch_report: FetchReport
    funnel: list[FilterStageStats]
    metadata: dict[str, Any]


def default_filter_pipeline(
    include_non_eq: bool = False,
    min_history: int = 200,
) -> FilterPipeline:
    """Default two-stage pipeline: EQ series pre-fetch + 200-day minimum history post-fetch."""
    pre = [] if include_non_eq else [SeriesFilter(("EQ",))]
    post = [MinHistoryFilter(min_history)] if min_history > 0 else []
    return FilterPipeline(pre_fetch_filters=pre, post_fetch_filters=post)


def _join_universe_and_metrics(
    universe_df: pd.DataFrame,
    metrics_df: pd.DataFrame,
    symbol_map: dict[str, str],
) -> pd.DataFrame:
    """Merge constituent metadata with computed indicator snapshot keyed by NSE Symbol."""
    if universe_df.empty or metrics_df.empty:
        return pd.DataFrame()

    meta_indexed = universe_df.set_index("Symbol")
    joined = meta_indexed.join(metrics_df, how="inner").reset_index()
    joined["ProviderSymbol"] = joined["Symbol"].map(lambda s: symbol_map.get(s, f"{s}.NS"))
    return joined


def run_screener(
    pipeline: FilterPipeline | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    source: str = "yahoo",
    batch_size: int = 50,
    symbol_overrides: dict[str, str] | None = None,
    min_sparse_days: int = 200,
    constituents_df: pd.DataFrame | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> ScreenerResult:
    """
    Execute the two-stage NIFTY 500 screener:
    1. Ingest fresh NIFTY 500 constituents (or use provided DataFrame).
    2. Apply Stage 1 pre-fetch universe filters (Industry, Series, Exclusions).
    3. Batch-fetch historical OHLCV for surviving symbols via adapter.
    4. Compute vectorized technical, volatility, and liquidity indicators.
    5. Apply Stage 2 post-fetch technical/metric filters.
    """
    active_pipeline = pipeline or default_filter_pipeline()

    if end_date is None:
        end_dt = date.today()
        end_date = end_dt.strftime("%Y-%m-%d")
    else:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d").date()

    if start_date is None:
        start_dt = end_dt - timedelta(days=lookback_days)
        start_date = start_dt.strftime("%Y-%m-%d")

    if progress_cb is not None:
        progress_cb(0, 1, "Fetching fresh NIFTY 500 constituents...")

    raw_constituents = (
        constituents_df.copy() if constituents_df is not None else fetch_nifty500_constituents()
    )

    pre_universe, pre_stats = active_pipeline.run_pre_fetch(raw_constituents)

    panel, fetch_report = fetch_nifty500_panel(
        pre_universe,
        start_date=start_date,
        end_date=end_date,
        source=source,
        batch_size=batch_size,
        symbol_overrides=symbol_overrides,
        min_sparse_days=min_sparse_days,
        progress_cb=progress_cb,
    )

    metrics_df = compute_screener_metrics(panel) if not panel.empty else pd.DataFrame()
    all_metrics_df = _join_universe_and_metrics(pre_universe, metrics_df, fetch_report.symbol_map)

    if not metrics_df.empty:
        pass_mask, post_stats = active_pipeline.run_post_fetch(pre_universe, metrics_df, panel)
        passed_symbols = set(pass_mask[pass_mask].index)
        screened_df = all_metrics_df[all_metrics_df["Symbol"].isin(passed_symbols)].reset_index(drop=True)
    else:
        post_stats = []
        screened_df = pd.DataFrame(columns=all_metrics_df.columns)

    fetch_stage = FilterStageStats(
        stage="post_fetch",
        name="AdapterFetch",
        description=f"Fetched {source} OHLCV ({len(fetch_report.failed)} failed, {len(fetch_report.sparse)} sparse)",
        before_count=len(pre_universe),
        after_count=len(fetch_report.succeeded),
    )
    funnel = [*pre_stats, fetch_stage, *post_stats]

    metadata = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "start_date": start_date,
        "end_date": end_date,
        "universe_count": len(raw_constituents),
        "pre_fetch_count": len(pre_universe),
        "fetched_count": len(fetch_report.succeeded),
        "failed_count": len(fetch_report.failed),
        "sparse_count": len(fetch_report.sparse),
        "passed_count": len(screened_df),
    }

    return ScreenerResult(
        constituents=raw_constituents,
        pre_fetch_universe=pre_universe,
        screened_df=screened_df,
        all_metrics_df=all_metrics_df,
        panel=panel,
        fetch_report=fetch_report,
        funnel=funnel,
        metadata=metadata,
    )


def build_issues_dataframe(result: ScreenerResult) -> pd.DataFrame:
    """Build a diagnostic table of failed or sparse tickers from FetchReport."""
    universe_lookup = result.pre_fetch_universe.set_index("Symbol") if not result.pre_fetch_universe.empty else pd.DataFrame()
    trading_days_map = (
        dict(zip(result.all_metrics_df["Symbol"], result.all_metrics_df["TradingDays"]))
        if not result.all_metrics_df.empty
        else {}
    )

    rows: list[dict[str, Any]] = []
    for status, symbols in (("Failed", result.fetch_report.failed), ("Sparse", result.fetch_report.sparse)):
        for sym in symbols:
            meta = universe_lookup.loc[sym] if (not universe_lookup.empty and sym in universe_lookup.index) else {}
            rows.append(
                {
                    "Symbol": sym,
                    "Company Name": meta.get("Company Name", "") if hasattr(meta, "get") else "",
                    "Industry": meta.get("Industry", "") if hasattr(meta, "get") else "",
                    "Series": meta.get("Series", "") if hasattr(meta, "get") else "",
                    "ProviderSymbol": result.fetch_report.symbol_map.get(sym, f"{sym}.NS"),
                    "Status": status,
                    "TradingDays": trading_days_map.get(sym, 0),
                }
            )

    return pd.DataFrame(
        rows,
        columns=["Symbol", "Company Name", "Industry", "Series", "ProviderSymbol", "Status", "TradingDays"],
    )


def build_metadata_dataframe(result: ScreenerResult) -> pd.DataFrame:
    """Combine run metadata and stage-by-stage filter funnel into a structured DataFrame."""
    rows: list[dict[str, Any]] = [
        {"Section": "Run Metadata", "Item": k, "Detail": str(v), "Before": "", "After": ""}
        for k, v in result.metadata.items()
    ]
    for step in result.funnel:
        rows.append(
            {
                "Section": f"Funnel ({step.stage})",
                "Item": step.name,
                "Detail": step.description,
                "Before": step.before_count,
                "After": step.after_count,
            }
        )
    if result.fetch_report.errors:
        for key, msg in result.fetch_report.errors.items():
            rows.append(
                {"Section": "Batch Errors", "Item": key, "Detail": msg, "Before": "", "After": ""}
            )
    return pd.DataFrame(rows)


def export_screener_csv_bytes(result: ScreenerResult) -> bytes:
    """Serialize screened results table as UTF-8 CSV bytes."""
    return result.screened_df.to_csv(index=False).encode("utf-8")


def export_screener_excel_bytes(result: ScreenerResult) -> bytes:
    """Build a multi-sheet .xlsx workbook (Screened Results, Failed & Sparse Tickers, Run Metadata)."""
    output = io.BytesIO()
    issues_df = build_issues_dataframe(result)
    metadata_df = build_metadata_dataframe(result)

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        result.screened_df.to_excel(writer, sheet_name="Screened Results", index=False)
        issues_df.to_excel(writer, sheet_name="Failed & Sparse Tickers", index=False)
        metadata_df.to_excel(writer, sheet_name="Run Metadata", index=False)

    return output.getvalue()


def to_selected_securities(
    screened_df: pd.DataFrame,
    fetch_report: FetchReport,
    symbols: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Convert screened NSE constituents into InvestoScrapo `selected_list` security dicts."""
    if screened_df is None or screened_df.empty:
        return []

    subset = screened_df
    if symbols is not None:
        wanted = set(symbols)
        subset = screened_df[screened_df["Symbol"].isin(wanted)]

    items: list[dict[str, Any]] = []
    for _, row in subset.iterrows():
        sym = str(row["Symbol"])
        provider_sym = fetch_report.symbol_map.get(sym, f"{sym}.NS")
        items.append(
            {
                "id": provider_sym,
                "symbol": provider_sym,
                "description": str(row.get("Company Name", sym)),
                "exchange": "NSI",
                "type": f"EQUITY ({row.get('Series', 'EQ')})",
                "source": "Yahoo Finance",
                "nse_symbol": sym,
                "isin": str(row.get("ISIN Code", "")),
            }
        )
    return items
