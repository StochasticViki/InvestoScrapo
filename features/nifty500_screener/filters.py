"""Two-stage composable filtration pipeline for the NIFTY 500 Screener."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal, Sequence

import pandas as pd

from features.nifty500_screener.indicators import (
    TriangleMode,
    compute_triangle_columns,
)

FilterStage = Literal["pre_fetch", "post_fetch"]


@dataclass
class FilterStageStats:
    """Funnel diagnostics for a single filter execution step."""

    stage: FilterStage
    name: str
    description: str
    before_count: int
    after_count: int


class BaseFilter:
    """Base protocol for composable pre-fetch and post-fetch filters."""

    stage: FilterStage = "post_fetch"
    name: str = "BaseFilter"
    description: str = ""

    def mask(
        self,
        universe: pd.DataFrame,
        metrics: pd.DataFrame | None = None,
        panel: pd.DataFrame | None = None,
    ) -> pd.Series:
        raise NotImplementedError


def _ensure_bool_mask(series: pd.Series, index: pd.Index) -> pd.Series:
    return series.reindex(index).fillna(False).astype(bool)


# ── Stage 1: Pre-Fetch Universe Filters ──────────────────────────────────────


class SeriesFilter(BaseFilter):
    """Filter NIFTY 500 constituents by Series before fetching prices (e.g., ['EQ'])."""

    stage: FilterStage = "pre_fetch"

    def __init__(self, allowed_series: Sequence[str] = ("EQ",)):
        self.allowed_series = {str(s).strip().upper() for s in allowed_series if str(s).strip()}
        self.name = "SeriesFilter"
        self.description = f"Series in {sorted(self.allowed_series)}"

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        if not self.allowed_series:
            return pd.Series(True, index=universe.index, dtype=bool)
        series_col = universe["Series"].astype(str).str.strip().str.upper()
        return _ensure_bool_mask(series_col.isin(self.allowed_series), universe.index)


class IndustryFilter(BaseFilter):
    """Filter NIFTY 500 constituents by Industry before fetching prices."""

    stage: FilterStage = "pre_fetch"

    def __init__(self, industries: Sequence[str]):
        self.industries = {str(ind).strip().lower() for ind in industries if str(ind).strip()}
        self.name = "IndustryFilter"
        self.description = f"Industry in {len(self.industries)} selected sector(s)"

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        if not self.industries:
            return pd.Series(True, index=universe.index, dtype=bool)
        ind_col = universe["Industry"].astype(str).str.strip().str.lower()
        return _ensure_bool_mask(ind_col.isin(self.industries), universe.index)


class ExcludeSymbolsFilter(BaseFilter):
    """Exclude specific NSE symbols before fetching prices."""

    stage: FilterStage = "pre_fetch"

    def __init__(self, symbols: Sequence[str]):
        self.symbols = {str(sym).strip().upper() for sym in symbols if str(sym).strip()}
        self.name = "ExcludeSymbolsFilter"
        self.description = f"Exclude {len(self.symbols)} symbol(s)"

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        if not self.symbols:
            return pd.Series(True, index=universe.index, dtype=bool)
        sym_col = universe["Symbol"].astype(str).str.strip().str.upper()
        return _ensure_bool_mask(~sym_col.isin(self.symbols), universe.index)


class IncludeSymbolsFilter(BaseFilter):
    """Restrict universe to an explicit whitelist of NSE symbols before fetching."""

    stage: FilterStage = "pre_fetch"

    def __init__(self, symbols: Sequence[str]):
        self.symbols = {str(sym).strip().upper() for sym in symbols if str(sym).strip()}
        self.name = "IncludeSymbolsFilter"
        self.description = f"Include {len(self.symbols)} symbol(s)"

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        if not self.symbols:
            return pd.Series(True, index=universe.index, dtype=bool)
        sym_col = universe["Symbol"].astype(str).str.strip().str.upper()
        return _ensure_bool_mask(sym_col.isin(self.symbols), universe.index)


# ── Stage 2: Post-Fetch Technical & Metric Filters ───────────────────────────


class MinHistoryFilter(BaseFilter):
    """Require at least `min_days` valid trading days (default 200 for SMA/EMA 200)."""

    stage: FilterStage = "post_fetch"

    def __init__(self, min_days: int = 200):
        self.min_days = min_days
        self.name = "MinHistoryFilter"
        self.description = f"TradingDays >= {min_days}"

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        return _ensure_bool_mask(metrics["TradingDays"] >= self.min_days, metrics.index)


class PriceRangeFilter(BaseFilter):
    """Filter by LatestClose within optional [min_price, max_price] bounds."""

    stage: FilterStage = "post_fetch"

    def __init__(self, min_price: float | None = None, max_price: float | None = None):
        self.min_price = min_price
        self.max_price = max_price
        self.name = "PriceRangeFilter"
        self.description = f"LatestClose in [{min_price}, {max_price}]"

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        cond = metrics["LatestClose"].notna()
        if self.min_price is not None:
            cond &= metrics["LatestClose"] >= self.min_price
        if self.max_price is not None:
            cond &= metrics["LatestClose"] <= self.max_price
        return _ensure_bool_mask(cond, metrics.index)


class SMATrendFilter(BaseFilter):
    """SMA 50/200 trend alignment (adapted from sample1.py, default bullish)."""

    stage: FilterStage = "post_fetch"

    def __init__(self, mode: Literal["bullish", "bearish"] = "bullish"):
        if mode not in ("bullish", "bearish"):
            raise ValueError(f"Unsupported SMATrendFilter mode: {mode!r}")
        self.mode = mode
        self.name = "SMATrendFilter"
        self.description = (
            "Close > SMA_50 > SMA_200" if mode == "bullish" else "SMA_200 > SMA_50 > Close"
        )

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        close = metrics["LatestClose"]
        sma50 = metrics["SMA_50"]
        sma200 = metrics["SMA_200"]
        if self.mode == "bullish":
            cond = (close > sma50) & (sma50 > sma200)
        else:
            cond = (sma200 > sma50) & (sma50 > close)
        return _ensure_bool_mask(cond, metrics.index)


class EMACross200Filter(BaseFilter):
    """9/21/200 EMA alignment: (EMA_9 > EMA_21) & (Close > EMA_200) from sample2.py."""

    stage: FilterStage = "post_fetch"

    def __init__(self):
        self.name = "EMACross200Filter"
        self.description = "(EMA_9 > EMA_21) & (LatestClose > EMA_200)"

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        return _ensure_bool_mask(metrics["EMA_9_21_200"], metrics.index)


class MACDBullishFilter(BaseFilter):
    """MACD Line > MACD Signal (with optional fresh bullish crossover) from sample2.py."""

    stage: FilterStage = "post_fetch"

    def __init__(self, require_fresh_cross: bool = False):
        self.require_fresh_cross = require_fresh_cross
        self.name = "MACDBullishFilter"
        self.description = (
            "MACD Line crossed above Signal" if require_fresh_cross else "MACD Line > MACD Signal"
        )

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        cond = metrics["MACD_Line"] > metrics["MACD_Signal"]
        if self.require_fresh_cross:
            cond &= metrics["MACD_FreshCross"]
        return _ensure_bool_mask(cond, metrics.index)


class ADXFilter(BaseFilter):
    """14-period Wilder ADX filter (default min_adx=20.0, optional DI+ > DI-) from sample2.py."""

    stage: FilterStage = "post_fetch"

    def __init__(self, min_adx: float = 20.0, require_di_plus_gt_minus: bool = False):
        self.min_adx = min_adx
        self.require_di_plus_gt_minus = require_di_plus_gt_minus
        self.name = "ADXFilter"
        suffix = " & DI+ > DI-" if require_di_plus_gt_minus else ""
        self.description = f"ADX >= {min_adx}{suffix}"

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        cond = metrics["ADX"] >= self.min_adx
        if self.require_di_plus_gt_minus:
            cond &= metrics["DI_Plus"] > metrics["DI_Minus"]
        return _ensure_bool_mask(cond, metrics.index)


class _BaseTriangleFilter(BaseFilter):
    """Shared implementation for Ascending and Symmetrical Triangle filters."""

    stage: FilterStage = "post_fetch"
    _pattern_col_bar: str
    _pattern_col_swing: str

    def __init__(
        self,
        mode: TriangleMode = "bar_diff",
        window: int = 30,
        threshold_pct: float = 0.008,
        min_points: int = 10,
    ):
        self.mode = mode
        self.window = window
        self.threshold_pct = threshold_pct
        self.min_points = min_points

    def _is_default_params(self) -> bool:
        return self.window == 30 and self.threshold_pct == 0.008 and self.min_points == 10

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        if self._is_default_params():
            col = self._pattern_col_bar if self.mode == "bar_diff" else self._pattern_col_swing
            if col in metrics.columns:
                return _ensure_bool_mask(metrics[col], metrics.index)

        if panel is None or panel.empty:
            return pd.Series(False, index=metrics.index, dtype=bool)

        flags = compute_triangle_columns(
            panel,
            mode=self.mode,
            window=self.window,
            threshold_pct=self.threshold_pct,
            min_points=self.min_points,
        )
        target_col = (
            "AscendingTriangle"
            if self._pattern_col_bar == "AscendingTriangle"
            else "SymmetricalTriangle"
        )
        return _ensure_bool_mask(flags[target_col], metrics.index)


class AscendingTriangleFilter(_BaseTriangleFilter):
    """Ascending triangle consolidation filter (bar_diff default or swing_regression)."""

    _pattern_col_bar = "AscendingTriangle"
    _pattern_col_swing = "AscendingTriangle_Swing"

    def __init__(
        self,
        mode: TriangleMode = "bar_diff",
        window: int = 30,
        threshold_pct: float = 0.008,
        min_points: int = 10,
    ):
        super().__init__(mode=mode, window=window, threshold_pct=threshold_pct, min_points=min_points)
        self.name = "AscendingTriangleFilter"
        self.description = f"Ascending Triangle ({mode}, window={window})"


class SymmetricalTriangleFilter(_BaseTriangleFilter):
    """Symmetrical triangle consolidation filter (bar_diff default or swing_regression)."""

    _pattern_col_bar = "SymmetricalTriangle"
    _pattern_col_swing = "SymmetricalTriangle_Swing"

    def __init__(
        self,
        mode: TriangleMode = "bar_diff",
        window: int = 30,
        min_points: int = 10,
    ):
        super().__init__(mode=mode, window=window, threshold_pct=0.008, min_points=min_points)
        self.name = "SymmetricalTriangleFilter"
        self.description = f"Symmetrical Triangle ({mode}, window={window})"


class VolatilityFilter(BaseFilter):
    """Filter by annualized log-return volatility (%) within [min_vol_pct, max_vol_pct]."""

    stage: FilterStage = "post_fetch"

    def __init__(self, min_vol_pct: float | None = None, max_vol_pct: float | None = None):
        self.min_vol_pct = min_vol_pct
        self.max_vol_pct = max_vol_pct
        self.name = "VolatilityFilter"
        self.description = f"AnnVolatilityPct in [{min_vol_pct}, {max_vol_pct}]"

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        cond = metrics["AnnVolatilityPct"].notna()
        if self.min_vol_pct is not None:
            cond &= metrics["AnnVolatilityPct"] >= self.min_vol_pct
        if self.max_vol_pct is not None:
            cond &= metrics["AnnVolatilityPct"] <= self.max_vol_pct
        return _ensure_bool_mask(cond, metrics.index)


class ThinlyTradedFilter(BaseFilter):
    """Exclude (or isolate) thinly traded stocks via average volume and zero-volume ratio."""

    stage: FilterStage = "post_fetch"

    def __init__(
        self,
        min_avg_volume: float = 50_000.0,
        max_zero_volume_ratio: float = 0.05,
        keep_liquid: bool = True,
    ):
        self.min_avg_volume = min_avg_volume
        self.max_zero_volume_ratio = max_zero_volume_ratio
        self.keep_liquid = keep_liquid
        self.name = "ThinlyTradedFilter"
        self.description = (
            f"Liquid (AvgVol20 >= {min_avg_volume:,.0f}, ZeroVol <= {max_zero_volume_ratio:.0%})"
            if keep_liquid
            else f"Thinly traded only (AvgVol20 < {min_avg_volume:,.0f} or ZeroVol > {max_zero_volume_ratio:.0%})"
        )

    def mask(self, universe: pd.DataFrame, metrics: pd.DataFrame, panel=None) -> pd.Series:
        is_liquid = (metrics["AvgVolume_20"] >= self.min_avg_volume) & (
            metrics["ZeroVolumeRatio"] <= self.max_zero_volume_ratio
        )
        cond = is_liquid if self.keep_liquid else (metrics["AvgVolume_20"].notna() & ~is_liquid)
        return _ensure_bool_mask(cond, metrics.index)


# ── Generic Combinators & Custom Lambda Wrapper ──────────────────────────────


class AllFilters(BaseFilter):
    """Logical AND combinator for filters sharing a stage."""

    def __init__(self, filters: Sequence[BaseFilter], name: str = "AllFilters"):
        if not filters:
            raise ValueError("AllFilters requires at least one child filter.")
        stages = {f.stage for f in filters}
        if len(stages) != 1:
            raise ValueError(f"AllFilters cannot mix pre_fetch and post_fetch stages: {stages}")
        self.stage = next(iter(stages))
        self.filters = list(filters)
        self.name = name
        self.description = " AND ".join(f.name for f in self.filters)

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        index = universe.index if self.stage == "pre_fetch" else metrics.index
        combined = pd.Series(True, index=index, dtype=bool)
        for flt in self.filters:
            combined &= _ensure_bool_mask(flt.mask(universe, metrics, panel), index)
        return combined


class AnyFilter(BaseFilter):
    """Logical OR combinator for filters sharing a stage."""

    def __init__(self, filters: Sequence[BaseFilter], name: str = "AnyFilter"):
        if not filters:
            raise ValueError("AnyFilter requires at least one child filter.")
        stages = {f.stage for f in filters}
        if len(stages) != 1:
            raise ValueError(f"AnyFilter cannot mix pre_fetch and post_fetch stages: {stages}")
        self.stage = next(iter(stages))
        self.filters = list(filters)
        self.name = name
        self.description = " OR ".join(f.name for f in self.filters)

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        index = universe.index if self.stage == "pre_fetch" else metrics.index
        combined = pd.Series(False, index=index, dtype=bool)
        for flt in self.filters:
            combined |= _ensure_bool_mask(flt.mask(universe, metrics, panel), index)
        return combined


class NotFilter(BaseFilter):
    """Logical negation of a single filter."""

    def __init__(self, child: BaseFilter, name: str | None = None):
        self.stage = child.stage
        self.child = child
        self.name = name or f"Not({child.name})"
        self.description = f"NOT ({child.description or child.name})"

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        index = universe.index if self.stage == "pre_fetch" else metrics.index
        return ~_ensure_bool_mask(self.child.mask(universe, metrics, panel), index)


class FunctionFilter(BaseFilter):
    """Custom predicate filter for ad-hoc rules without modifying pipeline/UI code."""

    def __init__(
        self,
        name: str,
        fn: Callable[[pd.DataFrame, pd.DataFrame | None, pd.DataFrame | None], pd.Series],
        stage: FilterStage = "post_fetch",
        description: str = "",
    ):
        self.name = name
        self.fn = fn
        self.stage = stage
        self.description = description or name

    def mask(self, universe: pd.DataFrame, metrics=None, panel=None) -> pd.Series:
        index = universe.index if self.stage == "pre_fetch" else metrics.index
        return _ensure_bool_mask(self.fn(universe, metrics, panel), index)


# ── Two-Stage Pipeline Orchestrator ──────────────────────────────────────────


@dataclass
class FilterPipeline:
    """Two-stage filter pipeline separating pre-fetch universe rules from post-fetch metric rules."""

    pre_fetch_filters: list[BaseFilter] = field(default_factory=list)
    post_fetch_filters: list[BaseFilter] = field(default_factory=list)

    @classmethod
    def from_filters(cls, filters: Sequence[BaseFilter]) -> "FilterPipeline":
        """Auto-partition an arbitrary sequence of filters into pre-fetch and post-fetch stages."""
        pre: list[BaseFilter] = []
        post: list[BaseFilter] = []
        for flt in filters:
            if flt.stage == "pre_fetch":
                pre.append(flt)
            elif flt.stage == "post_fetch":
                post.append(flt)
            else:
                raise ValueError(f"Unknown filter stage: {flt.stage!r}")
        return cls(pre_fetch_filters=pre, post_fetch_filters=post)

    def run_pre_fetch(self, constituents_df: pd.DataFrame) -> tuple[pd.DataFrame, list[FilterStageStats]]:
        """Execute Stage 1 filters on raw constituents prior to network fetches."""
        if constituents_df is None or constituents_df.empty:
            return pd.DataFrame(columns=constituents_df.columns if constituents_df is not None else []), []

        current = constituents_df.copy()
        stats: list[FilterStageStats] = []
        for flt in self.pre_fetch_filters:
            if flt.stage != "pre_fetch":
                raise ValueError(f"Expected pre_fetch filter, got {flt.name} ({flt.stage})")
            before = len(current)
            mask = _ensure_bool_mask(flt.mask(current, None, None), current.index)
            current = current.loc[mask].copy()
            stats.append(
                FilterStageStats(
                    stage="pre_fetch",
                    name=flt.name,
                    description=flt.description,
                    before_count=before,
                    after_count=len(current),
                )
            )
        return current.reset_index(drop=True), stats

    def run_post_fetch(
        self,
        universe_df: pd.DataFrame,
        metrics_df: pd.DataFrame,
        panel: pd.DataFrame,
    ) -> tuple[pd.Series, list[FilterStageStats]]:
        """Execute Stage 2 filters sequentially on fetched tickers, recording funnel counts."""
        if metrics_df is None or metrics_df.empty:
            return pd.Series(dtype=bool), []

        active_mask = pd.Series(True, index=metrics_df.index, dtype=bool)
        stats: list[FilterStageStats] = []

        for flt in self.post_fetch_filters:
            if flt.stage != "post_fetch":
                raise ValueError(f"Expected post_fetch filter, got {flt.name} ({flt.stage})")
            before = int(active_mask.sum())
            stage_mask = _ensure_bool_mask(flt.mask(universe_df, metrics_df, panel), metrics_df.index)
            active_mask &= stage_mask
            stats.append(
                FilterStageStats(
                    stage="post_fetch",
                    name=flt.name,
                    description=flt.description,
                    before_count=before,
                    after_count=int(active_mask.sum()),
                )
            )

        return active_mask, stats
