"""Vectorized technical indicators, liquidity/volatility metrics, and pattern detectors."""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd

TriangleMode = Literal["bar_diff", "swing_regression"]


def _extract_field(panel: pd.DataFrame, field: str) -> pd.DataFrame:
    """Extract a numeric (Date x Ticker) matrix for one OHLCV field."""
    if panel is None or panel.empty:
        return pd.DataFrame()
    if not isinstance(panel.columns, pd.MultiIndex):
        return pd.DataFrame()
    if field not in panel.columns.get_level_values(0):
        return pd.DataFrame()
    df = panel[field].copy()
    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.sort_index()


def _last_valid_series(df: pd.DataFrame) -> pd.Series:
    """Return the most recent non-NaN value per column."""
    if df.empty:
        return pd.Series(dtype=float)
    return df.ffill().iloc[-1]


def _prev_valid_series(df: pd.DataFrame) -> pd.Series:
    """Return the second-most-recent non-NaN value per column (for fresh crossover checks)."""
    if df.empty or len(df) < 2:
        return pd.Series(np.nan, index=df.columns, dtype=float)
    result = {}
    for col in df.columns:
        valid = df[col].dropna()
        result[col] = float(valid.iloc[-2]) if len(valid) >= 2 else np.nan
    return pd.Series(result, dtype=float)


def _trailing_mean(df: pd.DataFrame, window: int) -> pd.Series:
    """Mean of the trailing `window` non-NaN observations per column (ascending order)."""
    if df.empty:
        return pd.Series(dtype=float)
    result = {}
    for col in df.columns:
        valid = df[col].dropna()
        result[col] = float(valid.iloc[-window:].mean()) if len(valid) >= window else np.nan
    return pd.Series(result, dtype=float)


def compute_wilder_adx(
    high_df: pd.DataFrame,
    low_df: pd.DataFrame,
    close_df: pd.DataFrame,
    period: int = 14,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Compute vectorized Wilder ADX, DI+, DI-, and DX across all ticker columns.

    Matches sample2.py's Wilder EWM (alpha = 1 / period, adjust=False) across aligned OHLCV.
    """
    if high_df.empty or low_df.empty or close_df.empty:
        empty = pd.DataFrame(index=close_df.index, columns=close_df.columns, dtype=float)
        return empty, empty, empty, empty

    prev_close = close_df.shift(1)
    tr_raw = np.fmax(
        high_df - low_df,
        np.fmax((high_df - prev_close).abs(), (low_df - prev_close).abs()),
    )
    valid_hl = high_df.notna() & low_df.notna()
    tr = pd.DataFrame(tr_raw, index=close_df.index, columns=close_df.columns).where(valid_hl)

    hh = high_df - high_df.shift(1)
    ll = low_df.shift(1) - low_df

    dm_plus = pd.DataFrame(
        np.where((hh > ll) & (hh > 0), hh, 0.0),
        index=close_df.index,
        columns=close_df.columns,
    ).where(valid_hl)
    dm_minus = pd.DataFrame(
        np.where((ll > hh) & (ll > 0), ll, 0.0),
        index=close_df.index,
        columns=close_df.columns,
    ).where(valid_hl)

    alpha = 1.0 / period
    smooth_dm_plus = dm_plus.ewm(alpha=alpha, adjust=False).mean()
    smooth_dm_minus = dm_minus.ewm(alpha=alpha, adjust=False).mean()
    smooth_tr = tr.ewm(alpha=alpha, adjust=False).mean().replace(0.0, np.nan)

    di_plus = 100.0 * smooth_dm_plus / smooth_tr
    di_minus = 100.0 * smooth_dm_minus / smooth_tr
    dx_denom = (di_plus + di_minus).replace(0.0, np.nan)
    dx = 100.0 * (di_plus - di_minus).abs() / dx_denom
    adx = dx.ewm(alpha=alpha, adjust=False).mean()
    return adx, di_plus, di_minus, dx


def _extract_swing_points(values: np.ndarray, kind: Literal["high", "low"]) -> tuple[np.ndarray, np.ndarray]:
    """Identify local swing highs or swing lows; fall back to bucket extrema if fewer than 2 pivots."""
    n = len(values)
    idx_list: list[int] = []
    for i in range(1, n - 1):
        if kind == "high" and values[i] >= values[i - 1] and values[i] >= values[i + 1]:
            idx_list.append(i)
        elif kind == "low" and values[i] <= values[i - 1] and values[i] <= values[i + 1]:
            idx_list.append(i)

    if len(idx_list) >= 3:
        idx = np.asarray(idx_list, dtype=float)
        return idx, values[idx_list]

    # Fallback: split window into 3 buckets and take max/min of each bucket
    chunks = np.array_split(np.arange(n), min(4, n))
    b_idx: list[int] = []
    b_vals: list[float] = []
    for ch in chunks:
        if len(ch) == 0:
            continue
        pos = int(ch[np.argmax(values[ch])] if kind == "high" else ch[np.argmin(values[ch])])
        b_idx.append(pos)
        b_vals.append(float(values[pos]))
    return np.asarray(b_idx, dtype=float), np.asarray(b_vals, dtype=float)


def detect_triangle_pattern(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    pattern: Literal["ascending", "symmetrical"],
    mode: TriangleMode = "bar_diff",
    window: int = 30,
    threshold_pct: float = 0.008,
    min_points: int = 10,
    flat_slope_tol: float = 0.0015,
    min_slope: float = 0.0005,
    resistance_cv_tol: float = 0.03,
) -> bool:
    """
    Detect ascending or symmetrical triangle consolidation on chronological ascending OHLC series.

    Modes:
    - "bar_diff": bar-to-bar diff rule adapted from sample1.py using trailing `iloc[-window:]`.
    - "swing_regression": normalized linear regression slopes over local swing highs & lows.
    """
    df = pd.DataFrame({"High": high, "Low": low, "Close": close}).dropna()
    if len(df) < window or window < 5:
        return False

    recent = df.iloc[-window:]
    latest_close = float(recent["Close"].iloc[-1])
    if latest_close <= 0 or not np.isfinite(latest_close):
        return False

    if mode == "bar_diff":
        high_diff = recent["High"].diff()
        low_diff = recent["Low"].diff()
        rising_lows = int((low_diff > 0).sum()) >= min_points
        if pattern == "ascending":
            threshold = latest_close * threshold_pct
            flat_highs = int((high_diff.abs() < threshold).sum()) >= min_points
            return bool(flat_highs and rising_lows)
        falling_highs = int((high_diff < 0).sum()) >= min_points
        return bool(falling_highs and rising_lows)

    if mode == "swing_regression":
        xh, yh = _extract_swing_points(recent["High"].to_numpy(dtype=float), "high")
        xl, yl = _extract_swing_points(recent["Low"].to_numpy(dtype=float), "low")
        if len(xh) < 2 or len(xl) < 2 or np.ptp(xh) == 0 or np.ptp(xl) == 0:
            return False

        high_slope = float(np.polyfit(xh, yh, 1)[0]) / latest_close
        low_slope = float(np.polyfit(xl, yl, 1)[0]) / latest_close
        converging = low_slope > high_slope

        if pattern == "ascending":
            mean_yh = float(np.mean(yh))
            cv_yh = float(np.std(yh)) / mean_yh if mean_yh > 0 else np.inf
            return bool(
                abs(high_slope) <= flat_slope_tol
                and cv_yh <= resistance_cv_tol
                and low_slope >= min_slope
                and converging
            )

        return bool(high_slope <= -min_slope and low_slope >= min_slope and converging)

    raise ValueError(f"Unsupported triangle detection mode: {mode!r}")


def compute_triangle_columns(
    panel: pd.DataFrame,
    mode: TriangleMode = "bar_diff",
    window: int = 30,
    threshold_pct: float = 0.008,
    min_points: int = 10,
) -> pd.DataFrame:
    """Compute ascending and symmetrical triangle boolean flags per ticker."""
    high_df = _extract_field(panel, "High")
    low_df = _extract_field(panel, "Low")
    close_df = _extract_field(panel, "Close")
    if close_df.empty:
        return pd.DataFrame(columns=["AscendingTriangle", "SymmetricalTriangle"])

    rows: dict[str, dict[str, bool]] = {}
    for ticker in close_df.columns:
        h = high_df[ticker] if ticker in high_df.columns else pd.Series(dtype=float)
        l = low_df[ticker] if ticker in low_df.columns else pd.Series(dtype=float)
        c = close_df[ticker]
        rows[ticker] = {
            "AscendingTriangle": detect_triangle_pattern(
                h, l, c, pattern="ascending", mode=mode, window=window,
                threshold_pct=threshold_pct, min_points=min_points,
            ),
            "SymmetricalTriangle": detect_triangle_pattern(
                h, l, c, pattern="symmetrical", mode=mode, window=window,
                threshold_pct=threshold_pct, min_points=min_points,
            ),
        }
    return pd.DataFrame.from_dict(rows, orient="index")


def compute_screener_metrics(panel: pd.DataFrame) -> pd.DataFrame:
    """
    Compute vectorized snapshot indicators & risk/liquidity metrics across all tickers
    in a chronological (Price, Ticker) MultiIndex panel.
    """
    close_df = _extract_field(panel, "Close")
    if close_df.empty:
        return pd.DataFrame()

    high_df = _extract_field(panel, "High")
    low_df = _extract_field(panel, "Low")
    vol_df = _extract_field(panel, "Volume")

    # Coverage & latest price/volume
    trading_days = close_df.notna().sum(axis=0).astype(int)
    latest_close = _last_valid_series(close_df)
    prev_close = _prev_valid_series(close_df)
    latest_return_pct = ((latest_close / prev_close) - 1.0) * 100.0

    # SMAs (sample1.py)
    sma_50 = _trailing_mean(close_df, 50)
    sma_200 = _trailing_mean(close_df, 200)

    # EMAs & MACD (sample2.py)
    ema_9_df = close_df.ewm(span=9, adjust=False).mean()
    ema_21_df = close_df.ewm(span=21, adjust=False).mean()
    ema_200_df = close_df.ewm(span=200, adjust=False).mean()

    ema_12_df = close_df.ewm(span=12, adjust=False).mean()
    ema_26_df = close_df.ewm(span=26, adjust=False).mean()
    macd_line_df = ema_12_df - ema_26_df
    macd_signal_df = macd_line_df.ewm(span=9, adjust=False).mean()
    macd_hist_df = macd_line_df - macd_signal_df

    ema_9 = _last_valid_series(ema_9_df).where(trading_days >= 9)
    ema_21 = _last_valid_series(ema_21_df).where(trading_days >= 21)
    ema_200 = _last_valid_series(ema_200_df).where(trading_days >= 200)

    macd_line = _last_valid_series(macd_line_df).where(trading_days >= 26)
    macd_signal = _last_valid_series(macd_signal_df).where(trading_days >= 26)
    macd_hist = _last_valid_series(macd_hist_df).where(trading_days >= 26)
    prev_macd_line = _prev_valid_series(macd_line_df).where(trading_days >= 27)
    prev_macd_signal = _prev_valid_series(macd_signal_df).where(trading_days >= 27)
    macd_fresh_cross = (macd_line > macd_signal) & (prev_macd_line <= prev_macd_signal)

    # Wilder ADX (sample2.py)
    if not high_df.empty and not low_df.empty:
        adx_df, di_plus_df, di_minus_df, _ = compute_wilder_adx(high_df, low_df, close_df, period=14)
        adx = _last_valid_series(adx_df).where(trading_days >= 28)
        di_plus = _last_valid_series(di_plus_df).where(trading_days >= 28)
        di_minus = _last_valid_series(di_minus_df).where(trading_days >= 28)
    else:
        adx = pd.Series(np.nan, index=close_df.columns)
        di_plus = pd.Series(np.nan, index=close_df.columns)
        di_minus = pd.Series(np.nan, index=close_df.columns)

    # Return volatility & liquidity (shared primitives for Quick Exports / Thinly Traded)
    positive_close = close_df.where(close_df > 0)
    log_ret = np.log(positive_close / positive_close.shift(1))
    ann_volatility_pct = log_ret.iloc[-252:].std(ddof=0) * np.sqrt(252.0) * 100.0

    if not vol_df.empty:
        latest_volume = _last_valid_series(vol_df)
        avg_vol_20 = _trailing_mean(vol_df, 20)
        # Share of valid price bars where volume is 0 or missing
        valid_mask = close_df.notna()
        zero_vol = ((vol_df.fillna(0) <= 0) & valid_mask).sum(axis=0)
        zero_vol_ratio = zero_vol / trading_days.replace(0, np.nan)
    else:
        latest_volume = pd.Series(np.nan, index=close_df.columns)
        avg_vol_20 = pd.Series(np.nan, index=close_df.columns)
        zero_vol_ratio = pd.Series(np.nan, index=close_df.columns)

    metrics = pd.DataFrame(
        {
            "TradingDays": trading_days,
            "LatestClose": latest_close,
            "DailyReturnPct": latest_return_pct,
            "AnnVolatilityPct": ann_volatility_pct,
            "LatestVolume": latest_volume,
            "AvgVolume_20": avg_vol_20,
            "ZeroVolumeRatio": zero_vol_ratio,
            "SMA_50": sma_50,
            "SMA_200": sma_200,
            "EMA_9": ema_9,
            "EMA_21": ema_21,
            "EMA_200": ema_200,
            "EMA_9_21_200": (ema_9 > ema_21) & (latest_close > ema_200),
            "MACD_Line": macd_line,
            "MACD_Signal": macd_signal,
            "MACD_Hist": macd_hist,
            "MACD_FreshCross": macd_fresh_cross.fillna(False),
            "ADX": adx,
            "DI_Plus": di_plus,
            "DI_Minus": di_minus,
        }
    )
    metrics.index.name = "Symbol"

    # Compute default bar_diff and optional swing_regression triangle flags
    tri_bar = compute_triangle_columns(panel, mode="bar_diff")
    tri_swing = compute_triangle_columns(panel, mode="swing_regression")
    metrics["AscendingTriangle"] = tri_bar["AscendingTriangle"]
    metrics["SymmetricalTriangle"] = tri_bar["SymmetricalTriangle"]
    metrics["AscendingTriangle_Swing"] = tri_swing["AscendingTriangle"]
    metrics["SymmetricalTriangle_Swing"] = tri_swing["SymmetricalTriangle"]

    return metrics
