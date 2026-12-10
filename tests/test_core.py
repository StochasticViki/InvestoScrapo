import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

from bse_scraper.BSE_Client import bse_scraper
from bse_scraper.bsescraper.utils.transformer import (
    build_full_panel_with_ids as build_bse_panel,
)
from features.return_distribution.stats import Stats, calculate_statistics
from features.return_distribution.visualizer import generate_distribution_plot
from investoscrapo.scraper import Investing
from investoscrapo.utils.transformer import (
    build_full_panel_with_ids as build_investing_panel,
)
from nse_scraper.NSE_Client import nse_scraper
from yfin_search import yahoo_finance_search, yf_download


class TestTransformers(unittest.TestCase):
    def test_investing_panel_parses_and_sorts_chronologically(self):
        raw_df = pd.DataFrame(
            {
                "rowDate": ["Jan 03, 2025", "Jan 01, 2025", "Jan 02, 2025", "Jan 02, 2025"],
                "last_closeRaw": ["105.0", "100.0", "102.0", "102.5"],
                "last_openRaw": [103.0, 99.0, 100.0, 100.5],
                "last_maxRaw": [106.0, 101.0, 103.0, 103.5],
                "last_minRaw": [102.0, 98.0, 99.5, 100.0],
                "volumeRaw": [1500, 1000, 1200, 1250],
                "symbol": ["RELI"] * 4,
                "instrument_id": [18367] * 4,
            }
        )
        panel = build_investing_panel([raw_df])
        self.assertEqual(panel.index.name, "Date")
        self.assertTrue(panel.index.is_monotonic_increasing)
        self.assertEqual(list(panel.index), list(pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03"])))
        self.assertAlmostEqual(panel[("Close", 18367)].iloc[-1], 105.0)
        # Deduplication keeps last row for Jan 02
        self.assertAlmostEqual(panel[("Close", 18367)].iloc[1], 102.5)

    def test_investing_panel_empty_returns_empty_df(self):
        self.assertTrue(build_investing_panel([]).empty)
        self.assertTrue(build_investing_panel([pd.DataFrame()]).empty)

    def test_bse_panel_parses_and_sorts_chronologically(self):
        raw_df = pd.DataFrame(
            {
                "Date": ["03/01/2025", "01/01/2025", "02/01/2025"],
                "Close Price": [210.0, 200.0, 205.0],
                "Open Price": [206.0, 198.0, 201.0],
                "High Price": [212.0, 202.0, 207.0],
                "Low Price": [204.0, 197.0, 200.0],
                "No.of Shares": [3000, 1000, 2000],
                "ScripCode": ["500325"] * 3,
            }
        )
        panel = build_bse_panel([raw_df])
        self.assertTrue(panel.index.is_monotonic_increasing)
        self.assertAlmostEqual(panel[("Close", "500325")].iloc[0], 200.0)
        self.assertAlmostEqual(panel[("Close", "500325")].iloc[-1], 210.0)

    def test_bse_panel_empty_returns_empty_df(self):
        self.assertTrue(build_bse_panel([]).empty)


class TestScrapers(unittest.TestCase):
    def test_yf_download_empty_tickers_and_exception_safety(self):
        self.assertTrue(yf_download([], "2025-01-01", "2025-01-10").empty)
        with patch("yfin_search.yf.download", side_effect=RuntimeError("network error")):
            df = yf_download([{"symbol": "AAPL"}], "2025-01-01", "2025-01-10")
            self.assertTrue(df.empty)

    def test_yahoo_search_non_dict_returns_empty_list(self):
        with patch("yfin_search.yq_search", return_value="error"):
            self.assertEqual(yahoo_finance_search("AAPL"), [])

    def test_investing_search_empty_quotes_returns_empty_list(self):
        client = Investing()
        client.cookies = {"test": "1"}
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"quotes": []}
        with patch("investoscrapo.scraper.add_delay"), patch.object(
            client.session, "get", return_value=mock_resp
        ):
            self.assertEqual(client.fetch_search_results("NONEXISTENT"), [])

    def test_investing_threaded_request_skips_empty_df(self):
        client = Investing()
        with patch.object(client, "request_data", return_value=pd.DataFrame()):
            res = client.threaded_request([{"id": 1, "symbol": "X"}], "2025-01-01", "2025-01-10")
            self.assertEqual(res, [])

    def test_bse_search_handles_missing_span_and_403(self):
        client = bse_scraper()
        html = """
        <ul>
          <li class='quotemenu'><a href='#'>NO SPAN COMPANY</a></li>
          <li class='quotemenu'><a href='#'>RELIANCE<br/><span>REL INE002A01018 500325</span></a></li>
        </ul>
        """
        resp_200 = MagicMock(status_code=200, text=html)
        with patch("bse_scraper.BSE_Client.add_delay"), patch.object(
            client.session, "get", return_value=resp_200
        ):
            results = client.fetch_search_results("Reliance")
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["id"], "500325")

        resp_403 = MagicMock(status_code=403, text="Forbidden")
        with patch("bse_scraper.BSE_Client.add_delay"), patch.object(
            client.session, "get", return_value=resp_403
        ):
            self.assertEqual(client.fetch_search_results("Reliance"), [])

    def test_nse_search_none_cookies_and_404_does_not_crash(self):
        client = nse_scraper()
        self.assertIsNone(client.cookies)
        resp_404 = MagicMock(status_code=404, text="Not Found")
        with patch("nse_scraper.NSE_Client.add_delay"), patch.object(
            client.session, "get", return_value=resp_404
        ):
            self.assertEqual(client.fetch_search_results("Reliance"), [])


class TestReturnDistribution(unittest.TestCase):
    def test_stats_and_plot_all_distributions(self):
        rng = np.random.default_rng(7)
        dates = pd.date_range("2025-01-01", periods=100, freq="B")
        returns = pd.Series(rng.normal(0.0005, 0.015, 100), index=dates)
        stats = calculate_statistics(returns)
        self.assertIn("vol_annual", stats)

        all_dists = [
            "Normal Distribution",
            "Hyperbolic Secant",
            "Laplace Distribution",
            "Cauchy Distribution",
            "Generalized Normal",
            "Logistic Distribution",
            "Student's t Distribution",
            "Johnson's SU",
        ]
        fig = generate_distribution_plot(returns, all_dists)
        self.assertEqual(len(fig.data), 9)
        self.assertEqual(len(generate_distribution_plot(returns, None).data), 1)

    def test_stats_high_kurtosis_large_std_and_platykurtic(self):
        # Fat tails beyond old 0.5 bracket (kurt ~ 50) and std > 10% (alpha > 10)
        fat_tailed = np.concatenate([np.zeros(98), [-80.0, 80.0]]) + np.linspace(-0.5, 0.5, 100)
        s_fat = Stats(fat_tailed)
        self.assertGreaterEqual(s_fat.beta, 0.2)
        self.assertLess(s_fat.beta, 0.5)
        self.assertTrue(np.isfinite(s_fat.alpha))
        self.assertTrue(np.all(np.isfinite(s_fat.GeneralizedError)))
        self.assertTrue(np.all(np.isfinite(s_fat.Cauchy)))

        # Extreme spike with kurt >= ged_kurt(0.2) (~1968) clamps to beta == 0.2
        extreme = np.zeros(2500)
        extreme[0] = 500.0
        s_extreme = Stats(extreme)
        self.assertAlmostEqual(s_extreme.beta, 0.2)
        self.assertTrue(np.all(np.isfinite(s_extreme.GeneralizedError)))

        # Platykurtic: kurt < 1.8 (two symmetric clusters)
        bimodal = np.concatenate([np.full(50, -2.0), np.full(50, 2.0)]) + np.linspace(-0.01, 0.01, 100)
        s_plat = Stats(bimodal)
        self.assertAlmostEqual(s_plat.beta, 20.0)
        self.assertTrue(np.all(np.isfinite(s_plat.GeneralizedError)))

    def test_stats_degenerate_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            Stats(np.array([0.01, 0.02]))
        with self.assertRaises(ValueError):
            Stats(np.array([0.0, 0.0, 0.0, 0.0]))


class TestStreamlitApp(unittest.TestCase):
    def test_app_boots_with_yahoo_default_and_hmm_notice(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file("app.py").run(timeout=15)
        self.assertFalse(at.exception)

        # Default source should be Yahoo Finance
        source_pills = [p for p in at.button_group if p.label == "Source"]
        self.assertEqual(len(source_pills), 1)
        self.assertEqual(source_pills[0].value, "Yahoo Finance")

        # Active Hidden Markov Model state renders clean notice without crashing
        at_hmm = AppTest.from_file("app.py")
        at_hmm.session_state["feature_loaded"] = True
        at_hmm.session_state["active_feature"] = "hmm"
        at_hmm.run(timeout=15)
        self.assertFalse(at_hmm.exception)
        self.assertTrue(any("coming soon" in info.value.lower() for info in at_hmm.info))

    def test_return_distribution_ui_caches_across_sessions_and_skips_empty_cache(self):
        import streamlit as st
        from streamlit.testing.v1 import AppTest

        st.cache_data.clear()
        dates = pd.date_range("2025-01-01", periods=30, freq="B")
        rng = np.random.default_rng(11)
        close = 100.0 * np.exp(np.cumsum(rng.normal(0.001, 0.015, len(dates))))
        sample_df = pd.DataFrame(
            {("Close", "AAPL"): close},
            index=dates,
        )
        sample_df.columns = pd.MultiIndex.from_tuples(sample_df.columns, names=["Price", "Ticker"])
        selected = [
            {
                "id": "AAPL",
                "description": "Apple Inc.",
                "symbol": "AAPL",
                "exchange": "NMS",
                "type": "EQUITY",
                "source": "Yahoo Finance",
            }
        ]

        # Run 1: empty responses (3 retries in yf_download) -> must NOT be cached
        # Run 2: valid MultiIndex response -> cached in @st.cache_data
        # Run 3 (separate AppTest session): hits shared @st.cache_data without calling yf.download
        with patch(
            "yfin_search.yf.download",
            side_effect=[pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), sample_df],
        ) as mock_dl:
            at1 = AppTest.from_file("app.py")
            at1.session_state["selected_list"] = list(selected)
            at1.session_state["feature_loaded"] = True
            at1.session_state["active_feature"] = "ret"
            at1.run(timeout=15)
            self.assertFalse(at1.exception)
            self.assertEqual(mock_dl.call_count, 3)
            self.assertTrue(any("no data available" in err.value.lower() for err in at1.error))

            at2 = AppTest.from_file("app.py")
            at2.session_state["selected_list"] = list(selected)
            at2.session_state["feature_loaded"] = True
            at2.session_state["active_feature"] = "ret"
            at2.run(timeout=15)
            self.assertFalse(at2.exception)
            self.assertEqual(mock_dl.call_count, 4)
            self.assertTrue(any(m.label == "Mean Return" for m in at2.metric))

            at3 = AppTest.from_file("app.py")
            at3.session_state["selected_list"] = list(selected)
            at3.session_state["feature_loaded"] = True
            at3.session_state["active_feature"] = "ret"
            at3.run(timeout=15)
            self.assertFalse(at3.exception)
            self.assertEqual(mock_dl.call_count, 4)
            self.assertTrue(any(m.label == "Mean Return" for m in at3.metric))

        st.cache_data.clear()


if __name__ == "__main__":
    unittest.main()
