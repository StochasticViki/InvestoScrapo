import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import openpyxl
import pandas as pd

from features.nifty500_screener.__main__ import build_arg_parser, build_pipeline_from_args, main as cli_main
from features.nifty500_screener.adapter import fetch_nifty500_panel, map_symbols_to_provider
from features.nifty500_screener.constituents import (
    fetch_nifty500_constituents,
    parse_constituents_csv,
)
from features.nifty500_screener.filters import (
    ADXFilter,
    AllFilters,
    AnyFilter,
    AscendingTriangleFilter,
    EMACross200Filter,
    ExcludeSymbolsFilter,
    FilterPipeline,
    FunctionFilter,
    IncludeSymbolsFilter,
    IndustryFilter,
    MACDBullishFilter,
    MinHistoryFilter,
    NotFilter,
    PriceRangeFilter,
    SMATrendFilter,
    SeriesFilter,
    SymmetricalTriangleFilter,
    ThinlyTradedFilter,
    VolatilityFilter,
)
from features.nifty500_screener.indicators import (
    compute_screener_metrics,
    detect_triangle_pattern,
)
from features.nifty500_screener.pipeline import (
    export_screener_csv_bytes,
    export_screener_excel_bytes,
    run_screener,
    to_selected_securities,
)

SAMPLE_CSV = """Company Name,Industry,Symbol,Series,ISIN Code
ABB India Ltd.,Capital Goods,ABB,EQ,INE117A01022
Mahindra & Mahindra Ltd.,Automobile and Auto Components,M&M,EQ,INE101A01026
Bagmane Prime Office REIT,Realty,BAGMANE,RR,INE2OVN25015
Sterlite Technologies Ltd.,Telecommunication,STLTECH,BE,INE089C01029
Reliance Industries Ltd.,Oil Gas & Consumable Fuels,RELIANCE,EQ,INE002A01018
ABB India Ltd.,Capital Goods,ABB,EQ,INE117A01022
"""


def _make_ohlcv_panel(
    symbols: list[str],
    periods: int = 260,
    seed: int = 42,
    drift_map: dict[str, float] | None = None,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2025-01-01", periods=periods)
    frames = {}
    for sym in symbols:
        drift = (drift_map or {}).get(sym, 0.001)
        rets = rng.normal(drift, 0.012, size=periods)
        close = 100.0 * np.exp(np.cumsum(rets))
        open_ = close * (1.0 + rng.normal(0.0, 0.002, size=periods))
        high = np.maximum(open_, close) * (1.0 + rng.uniform(0.001, 0.012, size=periods))
        low = np.minimum(open_, close) * (1.0 - rng.uniform(0.001, 0.012, size=periods))
        vol = rng.integers(100_000, 500_000, size=periods).astype(float)
        frames[("Open", sym)] = open_
        frames[("High", sym)] = high
        frames[("Low", sym)] = low
        frames[("Close", sym)] = close
        frames[("Volume", sym)] = vol

    df = pd.DataFrame(frames, index=dates)
    df.columns = pd.MultiIndex.from_tuples(df.columns, names=["Price", "Ticker"])
    df.index.name = "Date"
    return df


def _sample2_reference_indicators(panel: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Reference formulas directly matching sample2.py for numerical equivalence checks."""
    df = pd.DataFrame(
        {
            "Close": panel[("Close", ticker)],
            "High": panel[("High", ticker)],
            "Low": panel[("Low", ticker)],
        }
    )
    df["EMA_9"] = df["Close"].ewm(span=9, adjust=False).mean()
    df["EMA_21"] = df["Close"].ewm(span=21, adjust=False).mean()
    df["EMA_200"] = df["Close"].ewm(span=200, adjust=False).mean()
    df["EMA_12"] = df["Close"].ewm(span=12, adjust=False).mean()
    df["EMA_26"] = df["Close"].ewm(span=26, adjust=False).mean()
    df["MACD_Line"] = df["EMA_12"] - df["EMA_26"]
    df["MACD_Signal"] = df["MACD_Line"].ewm(span=9, adjust=False).mean()

    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - df["Close"].shift(1)).abs(),
            (df["Low"] - df["Close"].shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1)
    hh = df["High"] - df["High"].shift(1)
    ll = df["Low"].shift(1) - df["Low"]
    dm_plus = np.where((hh > ll) & (hh > 0), hh, 0.0)
    dm_minus = np.where((ll > hh) & (ll > 0), ll, 0.0)
    s_dmp = pd.Series(dm_plus, index=df.index).ewm(alpha=1 / 14, adjust=False).mean()
    s_dmm = pd.Series(dm_minus, index=df.index).ewm(alpha=1 / 14, adjust=False).mean()
    s_tr = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["DI_Plus"] = 100 * s_dmp / s_tr
    df["DI_Minus"] = 100 * s_dmm / s_tr
    df["DX"] = 100 * (df["DI_Plus"] - df["DI_Minus"]).abs() / (df["DI_Plus"] + df["DI_Minus"])
    df["ADX"] = df["DX"].ewm(alpha=1 / 14, adjust=False).mean()
    return df


class TestConstituentsAndAdapter(unittest.TestCase):
    def test_parse_constituents_csv_and_deduplication(self):
        df = parse_constituents_csv(SAMPLE_CSV)
        self.assertEqual(len(df), 5)
        self.assertIn("M&M", df["Symbol"].tolist())
        self.assertIn("RR", df["Series"].tolist())

        with self.assertRaises(ValueError):
            parse_constituents_csv("Wrong,Header\n1,2\n")
        with self.assertRaises(ValueError):
            parse_constituents_csv("   ")

    def test_fetch_constituents_recovers_after_403_warmup(self):
        resp_403 = MagicMock(status_code=403, text="Forbidden")
        resp_home = MagicMock(status_code=200, text="<html></html>")
        resp_200 = MagicMock(status_code=200, text=SAMPLE_CSV)
        mock_sess = MagicMock()
        mock_sess.__enter__.return_value = mock_sess
        mock_sess.get.side_effect = [resp_403, resp_home, resp_200]

        with patch("features.nifty500_screener.constituents.requests.Session", return_value=mock_sess), patch(
            "features.nifty500_screener.constituents.time.sleep"
        ):
            df = fetch_nifty500_constituents()
            self.assertEqual(len(df), 5)

    def test_symbol_mapping_overrides_and_unsupported_source(self):
        mapped = map_symbols_to_provider(
            ["ABB", "M&M", "OLDNAME"],
            source="yahoo",
            symbol_overrides={"OLDNAME": "NEWNAME.NS"},
        )
        self.assertEqual(mapped, {"ABB": "ABB.NS", "M&M": "M&M.NS", "OLDNAME": "NEWNAME.NS"})
        with self.assertRaises(NotImplementedError):
            map_symbols_to_provider(["ABB"], source="nse")

    def test_batched_fetch_reports_failed_and_sparse_tickers(self):
        constituents = parse_constituents_csv(SAMPLE_CSV)
        # 5 symbols -> batch_size=2 produces 3 chunks: [ABB, M&M], [BAGMANE, STLTECH], [RELIANCE]
        batch1 = _make_ohlcv_panel(["ABB.NS", "M&M.NS"], periods=220)
        # Make BAGMANE sparse (10 days) and STLTECH all-NaN (failed)
        batch2 = _make_ohlcv_panel(["BAGMANE.NS", "STLTECH.NS"], periods=220)
        for field in ("Open", "High", "Low", "Close", "Volume"):
            batch2[(field, "STLTECH.NS")] = np.nan
            batch2.loc[batch2.index[:-10], (field, "BAGMANE.NS")] = np.nan
        batch3 = _make_ohlcv_panel(["RELIANCE.NS"], periods=220)

        with patch(
            "features.nifty500_screener.adapter.yf_download",
            side_effect=[batch1, batch2, batch3],
        ) as mock_dl:
            panel, report = fetch_nifty500_panel(
                constituents,
                start_date="2025-01-01",
                end_date="2025-12-31",
                batch_size=2,
                inter_batch_delay=0.0,
                min_sparse_days=200,
            )

        self.assertEqual(mock_dl.call_count, 3)
        self.assertEqual(set(report.succeeded), {"ABB", "M&M", "BAGMANE", "RELIANCE"})
        self.assertEqual(report.failed, ["STLTECH"])
        self.assertEqual(report.sparse, ["BAGMANE"])
        self.assertIn(("Close", "M&M"), panel.columns)
        self.assertNotIn(("Close", "STLTECH"), panel.columns)
        self.assertTrue(panel.index.is_monotonic_increasing)


class TestIndicatorsAndPatterns(unittest.TestCase):
    def test_vectorized_indicators_match_sample2_reference(self):
        panel = _make_ohlcv_panel(["ABB", "RELIANCE"], periods=260, seed=10)
        metrics = compute_screener_metrics(panel)

        for sym in ("ABB", "RELIANCE"):
            ref = _sample2_reference_indicators(panel, sym).iloc[-1]
            row = metrics.loc[sym]
            for col in ("EMA_9", "EMA_21", "EMA_200", "MACD_Line", "MACD_Signal", "DI_Plus", "DI_Minus", "ADX"):
                self.assertAlmostEqual(float(row[col]), float(ref[col]), places=9, msg=f"{sym}:{col}")

    def test_triangle_patterns_bar_diff_and_swing_regression(self):
        n = 30
        dates = pd.bdate_range("2025-06-01", periods=n)

        # Ascending triangle: flat resistance around 110, steadily rising lows from 95 -> 108
        high_asc = pd.Series(110.0 + np.sin(np.arange(n)) * 0.15, index=dates)
        low_asc = pd.Series(np.linspace(95.0, 108.0, n), index=dates)
        close_asc = (high_asc + low_asc) / 2.0
        self.assertTrue(detect_triangle_pattern(high_asc, low_asc, close_asc, "ascending", mode="bar_diff"))
        self.assertTrue(detect_triangle_pattern(high_asc, low_asc, close_asc, "ascending", mode="swing_regression"))
        self.assertFalse(detect_triangle_pattern(high_asc, low_asc, close_asc, "symmetrical", mode="swing_regression"))

        # Symmetrical triangle: falling highs 120 -> 106, rising lows 90 -> 104
        high_sym = pd.Series(np.linspace(120.0, 106.0, n), index=dates)
        low_sym = pd.Series(np.linspace(90.0, 104.0, n), index=dates)
        close_sym = (high_sym + low_sym) / 2.0
        self.assertTrue(detect_triangle_pattern(high_sym, low_sym, close_sym, "symmetrical", mode="bar_diff"))
        self.assertTrue(detect_triangle_pattern(high_sym, low_sym, close_sym, "symmetrical", mode="swing_regression"))


class TestTwoStageFilterPipeline(unittest.TestCase):
    def test_two_stage_pipeline_skips_excluded_sectors_before_fetch(self):
        constituents = parse_constituents_csv(SAMPLE_CSV)
        pipeline = FilterPipeline(
            pre_fetch_filters=[
                SeriesFilter(("EQ",)),
                IndustryFilter(["Capital Goods", "Oil Gas & Consumable Fuels"]),
                ExcludeSymbolsFilter(["RELIANCE"]),
            ],
            post_fetch_filters=[
                MinHistoryFilter(200),
                SMATrendFilter(mode="bullish"),
                EMACross200Filter(),
                MACDBullishFilter(),
                ADXFilter(min_adx=5.0),
                VolatilityFilter(min_vol_pct=0.0, max_vol_pct=100.0),
                ThinlyTradedFilter(min_avg_volume=10_000.0, max_zero_volume_ratio=0.1),
                PriceRangeFilter(min_price=10.0),
            ],
        )

        # Only ABB survives pre-fetch -> yf_download must only be asked for ABB.NS
        abb_panel = _make_ohlcv_panel(["ABB.NS"], periods=260, drift_map={"ABB.NS": 0.004})
        with patch("features.nifty500_screener.adapter.yf_download", return_value=abb_panel) as mock_dl:
            result = run_screener(
                pipeline=pipeline,
                start_date="2025-01-01",
                end_date="2025-12-31",
                constituents_df=constituents,
            )

        self.assertEqual(mock_dl.call_count, 1)
        called_symbols = [t["symbol"] for t in mock_dl.call_args.args[0]]
        self.assertEqual(called_symbols, ["ABB.NS"])
        self.assertEqual(result.metadata["universe_count"], 5)
        self.assertEqual(result.metadata["pre_fetch_count"], 1)
        self.assertEqual(result.screened_df["Symbol"].tolist(), ["ABB"])

    def test_combinators_and_stage_validation(self):
        universe = parse_constituents_csv(SAMPLE_CSV)
        panel = _make_ohlcv_panel(["ABB", "M&M", "RELIANCE"], periods=240)
        metrics = compute_screener_metrics(panel)

        # Combining pre_fetch and post_fetch inside AllFilters must fail fast
        with self.assertRaises(ValueError):
            AllFilters([SeriesFilter(("EQ",)), MinHistoryFilter(200)])

        or_flt = AnyFilter([IncludeSymbolsFilter(["ABB"]), IncludeSymbolsFilter(["M&M"])])
        self.assertEqual(int(or_flt.mask(universe).sum()), 2)

        not_flt = NotFilter(PriceRangeFilter(min_price=10_000.0))
        self.assertEqual(int(not_flt.mask(universe, metrics, panel).sum()), 3)

        fn_flt = FunctionFilter("CustomMinDays", lambda u, m, p: m["TradingDays"] >= 200)
        self.assertEqual(int(fn_flt.mask(universe, metrics, panel).sum()), 3)


class TestExportsCliAndUi(unittest.TestCase):
    def test_exports_selected_securities_and_cli(self):
        constituents = parse_constituents_csv(SAMPLE_CSV)
        panel = _make_ohlcv_panel(["ABB.NS", "RELIANCE.NS"], periods=250, drift_map={"ABB.NS": 0.003, "RELIANCE.NS": 0.003})

        with patch("features.nifty500_screener.pipeline.fetch_nifty500_constituents", return_value=constituents), patch(
            "features.nifty500_screener.adapter.yf_download", return_value=panel
        ):
            parser = build_arg_parser()
            args = parser.parse_args(["--symbols", "ABB", "RELIANCE", "--sma", "bullish", "--min-history", "200"])
            pipeline = build_pipeline_from_args(args)
            res = run_screener(pipeline=pipeline, start_date="2025-01-01", end_date="2025-12-31")

            csv_bytes = export_screener_csv_bytes(res)
            self.assertIn(b"Symbol", csv_bytes)

            xlsx_bytes = export_screener_excel_bytes(res)
            wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
            self.assertEqual(wb.sheetnames, ["Screened Results", "Failed & Sparse Tickers", "Run Metadata"])

            selected = to_selected_securities(res.screened_df, res.fetch_report)
            if not res.screened_df.empty:
                self.assertEqual(selected[0]["source"], "Yahoo Finance")
                self.assertTrue(selected[0]["symbol"].endswith(".NS"))

            with tempfile.TemporaryDirectory() as tmpdir:
                out_xlsx = Path(tmpdir) / "cli_out.xlsx"
                exit_code = cli_main(["--symbols", "ABB", "RELIANCE", "--out", str(out_xlsx)])
                self.assertEqual(exit_code, 0)
                self.assertTrue(out_xlsx.exists())

    def test_streamlit_nifty500_ui_runs_and_sends_to_selected(self):
        import streamlit as st
        from streamlit.testing.v1 import AppTest

        st.cache_data.clear()
        constituents = parse_constituents_csv(SAMPLE_CSV)
        abb_panel = _make_ohlcv_panel(["ABB.NS", "M&M.NS", "RELIANCE.NS"], periods=240)

        # 1) Verify full app.py renders NIFTY 500 Screener canvas & feature pill without exception
        with patch("features.nifty500_screener.ui.fetch_nifty500_constituents", return_value=constituents):
            at_app = AppTest.from_file("app.py")
            at_app.session_state["feature_loaded"] = True
            at_app.session_state["active_feature"] = "nifty500"
            at_app.run(timeout=20)
            self.assertFalse(at_app.exception)
            feat_pills = [p for p in at_app.button_group if p.label == "Features"][0]
            self.assertTrue(any(opt.content == "NIFTY 500 Screener" for opt in feat_pills.options))

        # 2) Verify multi-click interaction (Run -> Table -> Send to Selected -> Return Distribution switch)
        def _screener_harness():
            import streamlit as _st
            from features.nifty500_screener.ui import display_nifty500_screener_canvas

            if "selected_list" not in _st.session_state:
                _st.session_state.selected_list = []
            if "feature_loaded" not in _st.session_state:
                _st.session_state.feature_loaded = True
            if "active_feature" not in _st.session_state:
                _st.session_state.active_feature = "nifty500"
            display_nifty500_screener_canvas()

        with patch("features.nifty500_screener.ui.fetch_nifty500_constituents", return_value=constituents), patch(
            "features.nifty500_screener.pipeline.fetch_nifty500_constituents", return_value=constituents
        ), patch("features.nifty500_screener.adapter.yf_download", return_value=abb_panel):
            at = AppTest.from_function(_screener_harness)
            at.run(timeout=20)
            self.assertFalse(at.exception)

            run_btn = [b for b in at.button if b.label == "Run NIFTY 500 Screener"][0]
            run_btn.click().run(timeout=20)
            self.assertFalse(at.exception)
            self.assertTrue(any(m.label == "Passed" for m in at.metric))
            self.assertTrue(len(at.dataframe) >= 1)
            self.assertEqual(len(at.get("download_button")), 2)

            send_btn = [b for b in at.button if b.label == "Send to Selected Securities"][0]
            send_btn.click().run(timeout=20)
            self.assertFalse(at.exception)
            self.assertTrue(len(at.session_state["selected_list"]) > 0)
            self.assertEqual(at.session_state["selected_list"][0]["source"], "Yahoo Finance")

            # Clicking Send again should deduplicate without adding duplicates
            prev_len = len(at.session_state["selected_list"])
            send_btn = [b for b in at.button if b.label == "Send to Selected Securities"][0]
            send_btn.click().run(timeout=20)
            self.assertEqual(len(at.session_state["selected_list"]), prev_len)

            # Clicking Send & Open Return Distribution switches active_feature to 'ret'
            open_ret_btn = [b for b in at.button if b.label == "Send & Open Return Distribution"][0]
            open_ret_btn.click().run(timeout=20)
            self.assertFalse(at.exception)
            self.assertEqual(at.session_state["active_feature"], "ret")

        st.cache_data.clear()


if __name__ == "__main__":
    unittest.main()
