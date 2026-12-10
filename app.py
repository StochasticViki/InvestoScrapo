import streamlit as st
import pandas as pd
from investoscrapo.client import InvestingClient
import io
from datetime import date, datetime, timedelta
import base64
from yfin_search import yahoo_finance_search, yf_download
import numpy as np
import logging
from bse_scraper.BSE_Client import bse_scraper
from nse_scraper.NSE_Client import nse_scraper
from features.return_distribution.stats import calculate_statistics

investing = InvestingClient()
bse = bse_scraper()
nse = nse_scraper()

# ── Helper functions ──────────────────────────────────────────────────────────

@st.cache_data(ttl=900, show_spinner=False)
def _fetch_price_history_cached(source: str, security_id: str, symbol: str, description: str, start: str, end: str):
    security = {
        "id": security_id,
        "symbol": symbol,
        "description": description,
        "source": source,
    }
    if source == "BSE":
        raw = bse.threaded_request([security], start, end)
        if not raw:
            raise ValueError("Empty BSE response")
        df = bse.transform(raw)
    elif source == "Yahoo Finance":
        df = yf_download([security], start, end)
    elif source == "Investing.com":
        df = investing.Download_Historical([security], start, end)
    else:
        return None

    if df is None or df.empty:
        raise ValueError(f"No historical data returned for {symbol}")
    return df


def fetch_recent_data(security):
    start = st.session_state.from_date.strftime("%Y-%m-%d")
    end = st.session_state.to_date.strftime("%Y-%m-%d")
    source = security.get("source")
    if source == "NSE" or source not in SOURCE_MAP:
        return None
    try:
        return _fetch_price_history_cached(
            source,
            str(security.get("id", "")),
            str(security.get("symbol", "")),
            str(security.get("description", "")),
            start,
            end,
        )
    except Exception as exc:
        logger.warning("Failed to fetch %s data for %s: %s", source, security.get("symbol"), exc)
        return None


def calculate_returns(price_data):
    if price_data is None or price_data.empty or "Close" not in price_data.columns:
        return None
    if isinstance(price_data.columns, pd.MultiIndex):
        close = price_data["Close"].iloc[:, 0]
    else:
        close = price_data["Close"]
    close = pd.to_numeric(close, errors="coerce").dropna().sort_index()
    close = close[close > 0]
    if len(close) < 2:
        return None
    return np.log(close / close.shift(1)).dropna()


def search_bse(query):
    standardized_results = []
    bse_results = bse.fetch_search_results(query) or []

    for item in bse_results:
        if not item or item.get("description") == "No Match Found":
            break
        if not item.get("id"):
            continue
        result = {
            'id': item.get('id', 'N/A'),
            'description': item.get('description', 'N/A'),
            'symbol': item.get('id', 'N/A'),
            'exchange': 'BSE',
            'type': 'Stock - BSE',
            'isin': item.get('isin', 'N/A')
        }
        standardized_results.append(result)

    return standardized_results


# ── Feature: Return Distribution ──────────────────────────────────────────────

def plot_distribution_comparison(returns, distribution_type):
    from features.return_distribution.visualizer import generate_distribution_plot
    fig = generate_distribution_plot(returns, distribution_type)
    st.plotly_chart(fig, use_container_width=True)


def render_statistics_dashboard(stats):
    st.markdown("#### Summary Statistics")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Mean Return", f"{stats['mean']:.4f}%")
    c2.metric("Std Dev", f"{stats['std']:.4f}%")
    c3.metric("Ann. Volatility", f"{stats['vol_annual']:.2f}%")
    c4.metric("Median", f"{stats['median']:.4f}%")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Skewness", f"{stats['skew']:.4f}")
    c6.metric("Kurtosis", f"{stats['kurt']:.4f}")
    c7.metric("5th Percentile", f"{stats['p5']:.4f}%")
    c8.metric("95th Percentile", f"{stats['p95']:.4f}%")

    c9, c10, *_ = st.columns(4)
    c9.metric("Min Return", f"{stats['min']:.4f}%")
    c10.metric("Max Return", f"{stats['max']:.4f}%")


def render_distribution_tab(data):
    security = data['security']
    returns = data['returns']
    stats = data['stats']

    st.subheader(security['description'])
    render_statistics_dashboard(stats)

    st.markdown("---")

    col_selector, col_chart = st.columns([1, 5])

    with col_selector:
        st.markdown("#### Distributions")
        distribution_options = [
            "Normal Distribution",
            "Hyperbolic Secant",
            "Laplace Distribution",
            "Cauchy Distribution",
            "Generalized Normal",
            "Logistic Distribution",
            "Student's t Distribution",
            "Johnson's SU"
        ]
        selected_dists = st.pills(
            "Select Distributions",
            options=distribution_options,
            selection_mode="multi",
            label_visibility="collapsed",
            key=f"dist_{security['symbol']}"
        )

    with col_chart:
        plot_distribution_comparison(returns, selected_dists)


def display_return_distribution_canvas():
    if not st.session_state.selected_list:
        st.warning("No securities selected. Please add securities first.")
        return

    if st.button("✕ Close Feature", key="close_feature"):
        st.session_state.feature_loaded = False
        st.session_state.active_feature = None
        st.rerun()

    securities_data = {}
    failed = []

    with st.spinner("Fetching data and calculating returns..."):
        for security in st.session_state.selected_list:
            price_data = fetch_recent_data(security)
            returns = calculate_returns(price_data)
            if returns is None or returns.empty:
                failed.append(security['symbol'])
                continue
            try:
                stats = calculate_statistics(returns)
            except ValueError as exc:
                logger.warning("Statistics calculation skipped for %s: %s", security.get('symbol'), exc)
                failed.append(security['symbol'])
                continue
            securities_data[security['symbol']] = {
                'security': security,
                'returns': returns,
                'stats': stats
            }

    if failed:
        st.warning(f"Could not load data for: {', '.join(failed)}")

    if not securities_data:
        st.error("No data available for any selected security.")
        return

    tab_names = list(securities_data.keys())
    tabs = st.tabs(tab_names)

    for idx, tab in enumerate(tabs):
        with tab:
            render_distribution_tab(securities_data[tab_names[idx]])


# ── App config ────────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="VS Labs",
    page_icon=":chart_with_upwards_trend:",
    layout="wide",
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def set_background(image_file):
    with open(image_file, "rb") as f:
        img_data = f.read()
    b64_encoded = base64.b64encode(img_data).decode()
    style = f"""
        <style>
        .stApp {{
            background-image: url(data:image/jpeg;base64,{b64_encoded});
            background-size: cover;
            background-position: center;
            background-repeat: no-repeat;
        }}
        </style>
    """
    st.markdown(style, unsafe_allow_html=True)


set_background("assets/back.jpg")

st.markdown(
    """
    <style>
    div[data-testid="stContainer"][style*="height"] {
        background-color: rgba(11, 28, 45, 0.65);
        border-radius: 12px;
        padding: 0.75rem 1rem;
        border: 1px solid rgba(0, 229, 255, 0.15);
    }
    </style>
    """,
    unsafe_allow_html=True
)

st.markdown(
    """
    <style>
        .block-container {
            padding-top: 1.5rem;
        }
    </style>
    """,
    unsafe_allow_html=True
)

# ── Layout ────────────────────────────────────────────────────────────────────

"""
# :material/query_stats: VS Labs
Easy analysis of securities.
"""

col1, col2 = st.columns([1.5, 5])

modes_map = {
    "Beta": "beta",
    "Volatility": "vol",
    "Prices": "price",
    "Volume": "volume",
    "Thinly Traded": "tt",
}

feature_map = {
    "Return Distribution": "ret",
    "NIFTY 500 Screener": "nifty500",
    "Hidden Markov Model": "hmm",
}

SOURCE_MAP = {
    "NSE": "nse",
    "BSE": "bse",
    "Yahoo Finance": "yahoo",
    "Investing.com": "investing",
}

if "previous_source" not in st.session_state:
    st.session_state.previous_source = "Yahoo Finance"

if "watchlist" not in st.session_state:
    st.session_state.watchlist = []

if "search_results" not in st.session_state:
    st.session_state.search_results = []

if "selected_list" not in st.session_state:
    st.session_state.selected_list = []

if "from_date" not in st.session_state:
    st.session_state.from_date = date.today() - timedelta(days=365)

if "to_date" not in st.session_state:
    st.session_state.to_date = date.today()

if "feature_loaded" not in st.session_state:
    st.session_state.feature_loaded = False

if "active_feature" not in st.session_state:
    st.session_state.active_feature = None

with col1:
    with st.container(border=True):
        selected_modes = st.pills(
            "Quick Exports",
            options=list(modes_map.keys()),
            default=["Beta"],
            selection_mode="multi"
        )
    with st.container(border=True):
        st.subheader("Date Range")

        d1, d2 = st.columns(2)

        with d1:
            from_date = st.date_input(
                "From",
                value=st.session_state.from_date,
                max_value=st.session_state.to_date - timedelta(days=1),
            )

        with d2:
            to_date = st.date_input(
                "To",
                value=st.session_state.to_date,
                min_value=from_date + timedelta(days=1),
            )

        st.session_state.from_date = from_date
        st.session_state.to_date = to_date

    with st.container(border=True):
        selected_feature = st.pills(
            "Features",
            options=list(feature_map.keys()),
            selection_mode="single"
        )
        feature_load_clicked = st.button(
            "Load Feature",
            type="primary",
            icon=":material/rocket_launch:",
            icon_position="right",
            use_container_width=True
        )

active_modes = [modes_map[m] for m in selected_modes]
active_feature = feature_map[selected_feature] if selected_feature else None

if feature_load_clicked and active_feature:
    st.session_state.feature_loaded = True
    st.session_state.active_feature = active_feature

with col2:
    with st.container(border=True):

        h1, h2 = st.columns([5.5, 3.5])

        with h1:
            st.markdown("###  Search Securities")

        with h2:
            source = st.pills(
                "Source",
                options=list(SOURCE_MAP.keys()),
                default="Yahoo Finance",
                selection_mode="single",
                label_visibility="collapsed",
            )

        with st.form("search_form"):
            q1, q2 = st.columns([5, 1])

            with q1:
                query = st.text_input(
                    "Search",
                    placeholder="Search by name or symbol",
                    label_visibility="collapsed",
                )

            with q2:
                search_clicked = st.form_submit_button(
                    "Search",
                    use_container_width=True
                )

        if source != st.session_state.previous_source:
            st.session_state.search_results = []
            st.session_state.selected_list = []
            st.session_state.previous_source = source

        if search_clicked and query:
            if source == "NSE":
                st.info("NSE search and historical download are temporarily unavailable and planned for a future update.")
                st.session_state.search_results = []
            else:
                with st.spinner("Searching..."):
                    if source == "Yahoo Finance":
                        results = yahoo_finance_search(query)
                    elif source == "Investing.com":
                        results = investing.Search(query) or []
                    elif source == "BSE":
                        results = search_bse(query)
                    else:
                        results = []
                    for r in results:
                        r['source'] = source
                    st.session_state.search_results = results

        is_canvas_active = st.session_state.feature_loaded and st.session_state.active_feature in ("ret", "nifty500")
        if not is_canvas_active:
            st.markdown("### Results")

            results_container = st.container(height=350)

            with results_container:
                if source == "NSE":
                    st.info("NSE integration is currently unavailable. Please select Yahoo Finance, BSE, or Investing.com.")
                elif not st.session_state.search_results:
                    st.info("Search for a security to see results here.")
                else:
                    for idx, result in enumerate(st.session_state.search_results):
                        col_info, col_button = st.columns([4, 1])
                        with col_info:
                            st.markdown(f"""
                            **{result['description']}**
                            `{result['symbol']}` • {result['exchange']} • {result['type']}
                            """)
                        with col_button:
                            is_added = any(item["id"] == result["id"] for item in st.session_state.selected_list)
                            if not is_added:
                                if st.button("Add", key=f"add_{idx}_{result['id']}"):
                                    st.session_state.selected_list.append(result)
                                    st.rerun()
                            else:
                                st.success("✓")
                        st.divider()


if st.session_state.feature_loaded and st.session_state.active_feature == "ret":
    display_return_distribution_canvas()
elif st.session_state.feature_loaded and st.session_state.active_feature == "nifty500":
    from features.nifty500_screener.ui import display_nifty500_screener_canvas
    display_nifty500_screener_canvas()
elif st.session_state.feature_loaded and st.session_state.active_feature == "hmm":
    if st.button("✕ Close Feature", key="close_feature_hmm"):
        st.session_state.feature_loaded = False
        st.session_state.active_feature = None
        st.rerun()
    st.info("Hidden Markov Model analysis is coming soon.")

# ── Selected Securities ───────────────────────────────────────────────────────

if not (st.session_state.feature_loaded and st.session_state.active_feature in ("ret", "nifty500")):
    st.markdown("---")
    st.markdown("### 📋 Selected Securities")

    if not st.session_state.selected_list:
        st.info("No securities selected yet. Search and add securities above.")
    else:
        for idx, item in enumerate(st.session_state.selected_list):
            col_info, col_remove = st.columns([5, 1])

            with col_info:
                st.markdown(f"""
                **{item['description']}**
                `{item['symbol']}` • {item['exchange']} • {item['type']}
                """)

            with col_remove:
                if st.button("Remove", key=f"remove_{idx}_{item['id']}"):
                    st.session_state.selected_list.pop(idx)
                    st.rerun()

            st.divider()
