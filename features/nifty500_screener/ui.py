"""Streamlit UI canvas for the modular NIFTY 500 Screener feature."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from features.nifty500_screener.constituents import fetch_nifty500_constituents
from features.nifty500_screener.filters import (
    ADXFilter,
    AscendingTriangleFilter,
    BaseFilter,
    EMACross200Filter,
    ExcludeSymbolsFilter,
    FilterPipeline,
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
    ScreenerResult,
    build_issues_dataframe,
    export_screener_csv_bytes,
    export_screener_excel_bytes,
    run_screener,
    to_selected_securities,
)

LOOKBACK_PRESETS = {
    "1 Year (365d)": 365,
    "2 Years (730d)": 730,
    "3 Years (1095d)": 1095,
    "5 Years (1825d)": 1825,
}


@st.cache_data(ttl=3600, show_spinner=False)
def _load_industry_choices() -> list[str]:
    """Fetch industry options for UI dropdown without blocking constituent refresh on run."""
    df = fetch_nifty500_constituents()
    return sorted(df["Industry"].dropna().unique().tolist())


def _merge_into_selected_list(items: list[dict]) -> int:
    """Append security dicts into st.session_state.selected_list without duplicates."""
    existing_ids = {item.get("id") for item in st.session_state.selected_list}
    added = 0
    for item in items:
        if item.get("id") not in existing_ids:
            st.session_state.selected_list.append(item)
            existing_ids.add(item.get("id"))
            added += 1
    return added


def display_nifty500_screener_canvas() -> None:
    """Render the interactive NIFTY 500 Screener inside app.py."""
    h_left, h_right = st.columns([5, 1])
    with h_left:
        st.subheader("NIFTY 500 Screener & Filtration")
    with h_right:
        if st.button("✕ Close Feature", key="close_feature_nifty500", use_container_width=True):
            st.session_state.feature_loaded = False
            st.session_state.active_feature = None
            st.rerun()

    # Load industry list safely without hard-failing if offline
    industries: list[str] = []
    try:
        industries = _load_industry_choices()
    except Exception as exc:
        st.warning(f"Could not preload industry list ({exc}). You can still run the screener directly.")

    with st.container(border=True):
        st.markdown("#### Stage 1: Pre-Fetch Universe Filters & Horizon")
        u1, u2, u3 = st.columns([2, 1.5, 1.5])
        with u1:
            selected_industries = st.multiselect(
                "Industries (empty = all)",
                options=industries,
                key="n500_industries",
            )
        with u2:
            exclude_raw = st.text_input(
                "Exclude Symbols (comma-separated)",
                placeholder="e.g. IDEA, YESBANK",
                key="n500_exclude",
            )
            include_non_eq = st.checkbox(
                "Include non-EQ series (RR REITs, BE)",
                value=False,
                key="n500_include_non_eq",
            )
        with u3:
            lookback_label = st.selectbox(
                "Lookback Window",
                options=list(LOOKBACK_PRESETS.keys()),
                index=1,  # Default: 2 Years (730d)
                key="n500_lookback",
            )
            batch_size = st.number_input(
                "Batch Size",
                min_value=10,
                max_value=100,
                value=50,
                step=10,
                key="n500_batch_size",
            )

    with st.container(border=True):
        st.markdown("#### Stage 2: Technical, Pattern & Liquidity Filters")
        c1, c2, c3 = st.columns(3)

        with c1:
            min_history = st.number_input(
                "Min Trading Days",
                min_value=0,
                max_value=1000,
                value=200,
                step=10,
                key="n500_min_history",
            )
            use_sma = st.checkbox("SMA 50/200 Alignment (sample1.py)", value=False, key="n500_use_sma")
            sma_mode = st.radio(
                "SMA Direction",
                options=["bullish", "bearish"],
                index=0,
                horizontal=True,
                disabled=not use_sma,
                key="n500_sma_mode",
                help="bullish: Close > SMA_50 > SMA_200 | bearish: SMA_200 > SMA_50 > Close",
            )
            use_ema = st.checkbox(
                "9/21/200 EMA Alignment (sample2.py)",
                value=False,
                key="n500_use_ema",
            )

        with c2:
            use_macd = st.checkbox("MACD Line > Signal (sample2.py)", value=False, key="n500_use_macd")
            macd_fresh = st.checkbox(
                "Require Fresh MACD Crossover",
                value=False,
                disabled=not use_macd,
                key="n500_macd_fresh",
            )
            use_adx = st.checkbox("ADX Trend Strength (sample2.py)", value=False, key="n500_use_adx")
            a1, a2 = st.columns(2)
            with a1:
                min_adx = st.number_input(
                    "Min ADX",
                    min_value=0.0,
                    max_value=100.0,
                    value=20.0,
                    step=1.0,
                    disabled=not use_adx,
                    key="n500_min_adx",
                )
            with a2:
                require_di_plus = st.checkbox(
                    "DI+ > DI-",
                    value=False,
                    disabled=not use_adx,
                    key="n500_di_plus",
                )

        with c3:
            use_asc_tri = st.checkbox("Ascending Triangle (sample1.py)", value=False, key="n500_use_asc_tri")
            use_sym_tri = st.checkbox("Symmetrical Triangle (sample1.py)", value=False, key="n500_use_sym_tri")
            tri_mode = st.selectbox(
                "Triangle Detection Mode",
                options=["bar_diff", "swing_regression"],
                index=0,
                disabled=not (use_asc_tri or use_sym_tri),
                key="n500_tri_mode",
            )
            use_vol = st.checkbox("Volatility Filter (%)", value=False, key="n500_use_vol")
            v1, v2 = st.columns(2)
            with v1:
                min_vol = st.number_input("Min Vol %", min_value=0.0, value=0.0, step=5.0, disabled=not use_vol, key="n500_min_vol")
            with v2:
                max_vol = st.number_input("Max Vol %", min_value=0.0, value=60.0, step=5.0, disabled=not use_vol, key="n500_max_vol")

        with st.expander("Liquidity & Price Range Filters (Optional)", expanded=False):
            l1, l2, l3, l4 = st.columns(4)
            with l1:
                use_liquid = st.checkbox("Exclude Thinly Traded", value=False, key="n500_use_liquid")
            with l2:
                min_avg_vol = st.number_input(
                    "Min Avg 20d Vol",
                    min_value=0.0,
                    value=50_000.0,
                    step=10_000.0,
                    disabled=not use_liquid,
                    key="n500_min_avg_vol",
                )
            with l3:
                use_price = st.checkbox("Price Bounds", value=False, key="n500_use_price")
                min_price = st.number_input("Min Price", min_value=0.0, value=0.0, step=50.0, disabled=not use_price, key="n500_min_price")
            with l4:
                max_price = st.number_input("Max Price", min_value=0.0, value=100_000.0, step=500.0, disabled=not use_price, key="n500_max_price")

    run_clicked = st.button(
        "Run NIFTY 500 Screener",
        type="primary",
        icon=":material/filter_alt:",
        use_container_width=True,
        key="run_nifty500_btn",
    )

    if run_clicked:
        pre_filters: list[BaseFilter] = []
        if not include_non_eq:
            pre_filters.append(SeriesFilter(("EQ",)))
        if selected_industries:
            pre_filters.append(IndustryFilter(selected_industries))
        if exclude_raw.strip():
            excluded = [s.strip() for s in exclude_raw.split(",") if s.strip()]
            if excluded:
                pre_filters.append(ExcludeSymbolsFilter(excluded))

        post_filters: list[BaseFilter] = []
        if min_history > 0:
            post_filters.append(MinHistoryFilter(int(min_history)))
        if use_price:
            post_filters.append(PriceRangeFilter(min_price=float(min_price), max_price=float(max_price)))
        if use_sma:
            post_filters.append(SMATrendFilter(mode=sma_mode))
        if use_ema:
            post_filters.append(EMACross200Filter())
        if use_macd:
            post_filters.append(MACDBullishFilter(require_fresh_cross=macd_fresh))
        if use_adx:
            post_filters.append(ADXFilter(min_adx=float(min_adx), require_di_plus_gt_minus=require_di_plus))
        if use_asc_tri:
            post_filters.append(AscendingTriangleFilter(mode=tri_mode))
        if use_sym_tri:
            post_filters.append(SymmetricalTriangleFilter(mode=tri_mode))
        if use_vol:
            post_filters.append(VolatilityFilter(min_vol_pct=float(min_vol), max_vol_pct=float(max_vol)))
        if use_liquid:
            post_filters.append(ThinlyTradedFilter(min_avg_volume=float(min_avg_vol)))

        pipeline = FilterPipeline(pre_fetch_filters=pre_filters, post_fetch_filters=post_filters)
        lookback_days = LOOKBACK_PRESETS[lookback_label]
        end_dt = date.today()
        start_dt = end_dt - timedelta(days=lookback_days)

        progress_bar = st.progress(0.0, text="Initializing NIFTY 500 Screener...")

        def _on_progress(done: int, total: int, msg: str) -> None:
            frac = min(max(done / total, 0.0), 1.0) if total > 0 else 0.0
            progress_bar.progress(frac, text=msg)

        try:
            result = run_screener(
                pipeline=pipeline,
                start_date=start_dt.strftime("%Y-%m-%d"),
                end_date=end_dt.strftime("%Y-%m-%d"),
                lookback_days=lookback_days,
                batch_size=int(batch_size),
                min_sparse_days=int(min_history),
                progress_cb=_on_progress,
            )
            progress_bar.empty()
            st.session_state.nifty500_result = result
        except Exception as exc:
            progress_bar.empty()
            st.error(f"Screener failed: {exc}")
            return

    result: ScreenerResult | None = st.session_state.get("nifty500_result")
    if result is None:
        st.info("Configure your Stage 1 & Stage 2 filters above and click **Run NIFTY 500 Screener**.")
        return

    meta = result.metadata
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Universe", meta["universe_count"])
    m2.metric("Pre-Fetch", meta["pre_fetch_count"])
    m3.metric("Fetched OK", meta["fetched_count"])
    m4.metric("Failed / Sparse", f"{meta['failed_count']} / {meta['sparse_count']}")
    m5.metric("Passed", meta["passed_count"])

    with st.expander("Filter Funnel Diagnostics", expanded=False):
        funnel_rows = [
            {
                "Stage": step.stage,
                "Filter": step.name,
                "Rule": step.description,
                "Before": step.before_count,
                "After": step.after_count,
            }
            for step in result.funnel
        ]
        st.dataframe(pd.DataFrame(funnel_rows), use_container_width=True, hide_index=True)

    issues_df = build_issues_dataframe(result)
    if not issues_df.empty:
        with st.expander(f"Failed & Sparse Tickers ({len(issues_df)})", expanded=False):
            st.dataframe(issues_df, use_container_width=True, hide_index=True)

    st.markdown("#### Screened Stocks")
    if result.screened_df.empty:
        st.warning("No stocks matched all active criteria.")
        return

    st.dataframe(result.screened_df, use_container_width=True, hide_index=True)

    # Exports & Return Distribution Integration
    e1, e2 = st.columns(2)
    with e1:
        st.download_button(
            "Download CSV",
            data=export_screener_csv_bytes(result),
            file_name=f"nifty500_screened_{meta['end_date']}.csv",
            mime="text/csv",
            use_container_width=True,
            key="n500_dl_csv",
        )
    with e2:
        st.download_button(
            "Download Multi-Sheet Excel (.xlsx)",
            data=export_screener_excel_bytes(result),
            file_name=f"nifty500_screened_{meta['end_date']}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="n500_dl_xlsx",
        )

    st.markdown("---")
    st.markdown("#### Send Screened Stocks to Analysis")
    passed_syms = result.screened_df["Symbol"].tolist()
    pick_syms = st.multiselect(
        "Tickers to send to Selected Securities (leave empty to send top 10 passed stocks)",
        options=passed_syms,
        default=passed_syms[: min(5, len(passed_syms))],
        key="n500_send_syms",
    )
    target_syms = pick_syms if pick_syms else passed_syms[:10]

    s1, s2 = st.columns(2)
    with s1:
        if st.button("Send to Selected Securities", use_container_width=True, key="n500_send_btn"):
            items = to_selected_securities(result.screened_df, result.fetch_report, target_syms)
            added = _merge_into_selected_list(items)
            st.success(f"Added {added} security(ies) to Selected Securities (total: {len(st.session_state.selected_list)}).")
    with s2:
        if st.button("Send & Open Return Distribution", type="primary", use_container_width=True, key="n500_send_ret_btn"):
            items = to_selected_securities(result.screened_df, result.fetch_report, target_syms)
            _merge_into_selected_list(items)
            st.session_state.feature_loaded = True
            st.session_state.active_feature = "ret"
            st.rerun()
