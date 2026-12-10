"""Adapter bridging NIFTY 500 constituents to InvestoScrapo's historical fetchers."""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Callable, Sequence

import pandas as pd

from yfin_search import yf_download

# Lightweight overrides for NSE symbols whose provider ticker does not match {Symbol}.NS
SYMBOL_OVERRIDES: dict[str, str] = {}

STANDARD_PRICE_FIELDS = ("Open", "High", "Low", "Close", "Volume")


@dataclass
class FetchReport:
    """Summary of a batched bulk historical fetch run."""

    source: str
    requested: list[str]
    succeeded: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    sparse: list[str] = field(default_factory=list)
    symbol_map: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


def map_symbols_to_provider(
    symbols: Sequence[str],
    source: str = "yahoo",
    symbol_overrides: dict[str, str] | None = None,
) -> dict[str, str]:
    """Map NSE symbols to provider-specific tickers."""
    normalized_source = source.lower()
    if normalized_source != "yahoo":
        raise NotImplementedError(
            f"Bulk 500-ticker adapter currently supports source='yahoo'; '{source}' is not implemented."
        )

    overrides = dict(SYMBOL_OVERRIDES)
    if symbol_overrides:
        overrides.update(symbol_overrides)

    mapping: dict[str, str] = {}
    for sym in symbols:
        clean = str(sym).strip()
        if not clean:
            continue
        mapping[clean] = overrides.get(clean, f"{clean}.NS")
    return mapping


def _normalize_batch_panel(
    raw_df: pd.DataFrame,
    chunk_provider_symbols: Sequence[str],
    reverse_map: dict[str, str],
) -> pd.DataFrame:
    """Normalize a yfinance download frame into chronological (Price, NSE_Symbol) MultiIndex."""
    if raw_df is None or raw_df.empty:
        return pd.DataFrame()

    df = raw_df.copy()

    if isinstance(df.columns, pd.MultiIndex):
        # Ensure level 0 is Price field and level 1 is Ticker
        level0_vals = set(map(str, df.columns.get_level_values(0)))
        if not (level0_vals & set(STANDARD_PRICE_FIELDS)) and len(df.columns.levels) == 2:
            df = df.swaplevel(0, 1, axis=1)

        keep_fields = [f for f in STANDARD_PRICE_FIELDS if f in set(df.columns.get_level_values(0))]
        if not keep_fields:
            return pd.DataFrame()
        df = df.loc[:, df.columns.get_level_values(0).isin(keep_fields)]
        df.columns = pd.MultiIndex.from_tuples(
            [(str(price), reverse_map.get(str(ticker), str(ticker))) for price, ticker in df.columns],
            names=["Price", "Ticker"],
        )
    else:
        # Single-level columns (e.g. mocked single-ticker yf.download without MultiIndex)
        if len(chunk_provider_symbols) != 1:
            return pd.DataFrame()
        nse_sym = reverse_map.get(chunk_provider_symbols[0], chunk_provider_symbols[0])
        keep_fields = [f for f in STANDARD_PRICE_FIELDS if f in df.columns]
        if not keep_fields:
            return pd.DataFrame()
        df = df.loc[:, keep_fields]
        df.columns = pd.MultiIndex.from_product([keep_fields, [nse_sym]], names=["Price", "Ticker"])

    df.index = pd.to_datetime(df.index, errors="coerce")
    df = df[df.index.notna()].sort_index()
    df = df[~df.index.duplicated(keep="last")]
    df.index.name = "Date"
    return df


def fetch_nifty500_panel(
    constituents_df: pd.DataFrame,
    start_date: str,
    end_date: str,
    source: str = "yahoo",
    batch_size: int = 50,
    symbol_overrides: dict[str, str] | None = None,
    inter_batch_delay: float = 0.2,
    min_sparse_days: int = 200,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> tuple[pd.DataFrame, FetchReport]:
    """
    Fetch historical OHLCV in batches for filtered constituents using InvestoScrapo's data layer.

    Returns a chronological (Price, Ticker) MultiIndex DataFrame keyed by NSE Symbol,
    along with a FetchReport detailing succeeded, failed, and sparse tickers.
    """
    if constituents_df is None or constituents_df.empty:
        return pd.DataFrame(), FetchReport(source=source, requested=[])

    if batch_size < 1:
        raise ValueError("batch_size must be >= 1.")

    symbols = [str(s).strip() for s in constituents_df["Symbol"].tolist() if str(s).strip()]
    name_map = dict(zip(constituents_df["Symbol"], constituents_df["Company Name"]))
    symbol_map = map_symbols_to_provider(symbols, source=source, symbol_overrides=symbol_overrides)
    reverse_map = {prov: nse for nse, prov in symbol_map.items()}

    report = FetchReport(source=source, requested=symbols, symbol_map=symbol_map)

    chunks = [symbols[i : i + batch_size] for i in range(0, len(symbols), batch_size)]
    total_chunks = len(chunks)
    batch_panels: list[pd.DataFrame] = []

    for idx, chunk_syms in enumerate(chunks, start=1):
        if progress_cb is not None:
            progress_cb(idx - 1, total_chunks, f"Fetching batch {idx}/{total_chunks} ({len(chunk_syms)} tickers)...")

        chunk_providers = [symbol_map[sym] for sym in chunk_syms]
        ticker_dicts = [
            {
                "symbol": symbol_map[sym],
                "id": symbol_map[sym],
                "description": name_map.get(sym, sym),
            }
            for sym in chunk_syms
        ]

        try:
            raw_batch = yf_download(ticker_dicts, start_date, end_date)
            norm_batch = _normalize_batch_panel(raw_batch, chunk_providers, reverse_map)
            if norm_batch.empty:
                report.errors[f"batch_{idx}"] = "Empty response returned for batch."
            else:
                batch_panels.append(norm_batch)
        except Exception as exc:
            report.errors[f"batch_{idx}"] = str(exc)

        if idx < total_chunks and inter_batch_delay > 0:
            time.sleep(inter_batch_delay)

    if progress_cb is not None:
        progress_cb(total_chunks, total_chunks, "Consolidating historical panel...")

    if not batch_panels:
        report.failed = list(symbols)
        return pd.DataFrame(), report

    panel = pd.concat(batch_panels, axis=1).sort_index(axis=0).sort_index(axis=1)
    panel.index.name = "Date"

    if "Close" not in panel.columns.get_level_values(0):
        report.failed = list(symbols)
        return pd.DataFrame(), report

    close_df = panel["Close"]
    valid_tickers: list[str] = []
    for sym in symbols:
        if sym in close_df.columns:
            valid_count = int(pd.to_numeric(close_df[sym], errors="coerce").notna().sum())
            if valid_count > 0:
                report.succeeded.append(sym)
                valid_tickers.append(sym)
                if valid_count < min_sparse_days:
                    report.sparse.append(sym)
                continue
        report.failed.append(sym)

    if not valid_tickers:
        return pd.DataFrame(), report

    panel = panel.loc[:, panel.columns.get_level_values(1).isin(valid_tickers)]
    panel = panel.dropna(how="all")
    return panel, report
