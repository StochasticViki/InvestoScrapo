"""Fresh NIFTY 500 constituent ingestion from NSE Indices."""

from __future__ import annotations

import io
import time

from curl_cffi import requests
import pandas as pd

NIFTY500_CSV_URL = "https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv"
NIFTY500_HOME_URL = "https://www.niftyindices.com/"
REQUIRED_COLUMNS = ("Company Name", "Industry", "Symbol", "Series", "ISIN Code")


def _default_headers() -> dict[str, str]:
    return {
        "Accept": "text/csv,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": NIFTY500_HOME_URL,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }


def parse_constituents_csv(csv_text: str) -> pd.DataFrame:
    """Parse and validate a raw NIFTY 500 CSV string into a clean DataFrame."""
    if not csv_text or not csv_text.strip():
        raise ValueError("NIFTY 500 constituent CSV response is empty.")

    df = pd.read_csv(io.StringIO(csv_text), dtype=str)
    df.columns = [str(col).strip() for col in df.columns]

    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"NIFTY 500 CSV missing required columns: {missing}")

    cleaned = df.loc[:, list(REQUIRED_COLUMNS)].copy()
    for col in REQUIRED_COLUMNS:
        cleaned[col] = cleaned[col].fillna("").astype(str).str.strip()

    cleaned = cleaned[cleaned["Symbol"] != ""]
    cleaned = cleaned.drop_duplicates(subset=["Symbol"], keep="first").reset_index(drop=True)

    if cleaned.empty:
        raise ValueError("No valid constituent rows found in NIFTY 500 CSV.")

    return cleaned


def fetch_nifty500_constituents(
    url: str = NIFTY500_CSV_URL,
    timeout: int = 20,
    max_attempts: int = 3,
) -> pd.DataFrame:
    """Fetch and parse the latest NIFTY 500 constituent list from niftyindices.com."""
    last_error: Exception | None = None

    with requests.Session(impersonate="chrome") as session:
        session.headers.update(_default_headers())

        for attempt in range(max_attempts):
            try:
                if attempt > 0:
                    # Warm up homepage cookies when an initial direct CSV request is blocked
                    session.get(NIFTY500_HOME_URL, timeout=timeout)
                    time.sleep(1.0)

                response = session.get(url, timeout=timeout)
                if response.status_code == 200:
                    return parse_constituents_csv(response.text)

                last_error = RuntimeError(
                    f"HTTP {response.status_code} while fetching NIFTY 500 CSV from {url}"
                )
            except Exception as exc:
                last_error = exc

    raise RuntimeError(f"Failed to fetch NIFTY 500 constituents: {last_error}") from last_error
