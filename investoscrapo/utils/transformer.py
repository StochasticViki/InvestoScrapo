import pandas as pd


def build_full_panel_with_ids(raw):
    """
    Build a time-aligned panel with MultiIndex columns (Price, Ticker)
    indexed chronologically by Date.
    """
    if not raw:
        return pd.DataFrame()

    price_map = {
        "last_closeRaw": "Close",
        "last_openRaw": "Open",
        "last_maxRaw": "High",
        "last_minRaw": "Low",
        "volumeRaw": "Volume",
    }

    dfs = []

    for df in raw:
        if df is None or df.empty or "rowDate" not in df.columns:
            continue

        instrument = df["instrument_id"].iloc[0]
        available_cols = [col for col in price_map if col in df.columns]
        if not available_cols:
            continue

        temp = (
            df[["rowDate"] + available_cols]
            .rename(columns=price_map)
            .copy()
        )

        parsed_dates = pd.to_datetime(temp["rowDate"], format="%b %d, %Y", errors="coerce")
        if parsed_dates.isna().all():
            parsed_dates = pd.to_datetime(temp["rowDate"], errors="coerce")
        temp["rowDate"] = parsed_dates
        temp = temp.dropna(subset=["rowDate"]).set_index("rowDate").sort_index()
        temp = temp[~temp.index.duplicated(keep="last")]

        for col in temp.columns:
            temp[col] = pd.to_numeric(temp[col], errors="coerce")

        # Build MultiIndex columns (Price, Ticker)
        temp.columns = pd.MultiIndex.from_product(
            [temp.columns, [instrument]],
            names=["Price", "Ticker"]
        )

        dfs.append(temp)

    if not dfs:
        return pd.DataFrame()

    # Concatenate all tickers horizontally in chronological Date order
    final_df = pd.concat(dfs, axis=1).sort_index(axis=0).sort_index(axis=1)
    return final_df.rename_axis("Date")


