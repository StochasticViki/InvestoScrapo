import openpyxl.reader
import pandas as pd
import numpy as np
import openpyxl
from openpyxl import Workbook
from functools import reduce
from investoscrapo.configs.constants import *

import pandas as pd

def build_full_panel_with_ids(raw):
    """
    Build a time-aligned panel with MultiIndex columns:
      level 0: data field
      level 1: symbol (ticker)
    Includes static fields (symbol, instrument_id) repeated over time.
    """
    price_map = {
    "Close Price": "Close",
    "Open Price": "Open",
    "High Price": "High",
    "Low Price": "Low",
    "No.of Shares": "Volume",
    }

    dfs = []

    for df in raw:
        instrument = df["ScripCode"].iloc[0]

        temp = (
            df[["Date"] + list(price_map.keys())]
            .rename(columns=price_map)
            .set_index("Date")
        )

        # build MultiIndex columns (Price, instrument_id)
        temp.columns = pd.MultiIndex.from_product(
            [temp.columns, [instrument]],
            names=["Price", "Ticker"]
        )

        dfs.append(temp)

    # 6. Concatenate all tickers horizontally
    final_df = pd.concat(dfs, axis=1).sort_index(axis=1)
    final_df = final_df.rename_axis("Date")

    
    return final_df
    
