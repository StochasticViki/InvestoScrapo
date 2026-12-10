import pandas as pd
from yahooquery import search as yq_search
import yfinance as yf

def yahoo_finance_search(query):
    """
    Search for securities using Yahoo Finance
    
    Args:
        query (str): Search term (company name or symbol)
    
    Returns:
        list: List of dictionaries with standardized format matching investing.com structure
              Each dict contains: id, description, symbol, exchange, type
    """
    try:
        # Call yahooquery search
        raw_results = yq_search(query)
        
        # Check if quotes exist in results
        if not isinstance(raw_results, dict) or not raw_results.get('quotes'):
            return []
        
        # Convert Yahoo format to standardized format
        standardized_results = []
        
        for item in raw_results['quotes']:
            # Extract relevant fields
            result = {
                'id': item.get('symbol', ''),  # Use symbol as unique ID
                'description': item.get('longname') or item.get('shortname', 'N/A'),
                'symbol': item.get('symbol', 'N/A'),
                'exchange': item.get('exchange', 'N/A'),
                'type': item.get('quoteType', 'N/A'),  # e.g., EQUITY, ETF, etc.
            }
            
            standardized_results.append(result)
        
        return standardized_results
    
    except Exception as e:
        print(f"Error searching Yahoo Finance: {e}")
        return []

def yf_download(tickers, start_date, end_date):
    if not tickers:
        return pd.DataFrame()

    attempts = 0
    max_tries = 3
    data = pd.DataFrame()
    ticker_list = [ticker["symbol"] for ticker in tickers]
    while attempts < max_tries:
        try:
            downloaded = yf.download(ticker_list, start=start_date, end=end_date, interval="1d")
            if downloaded is not None and not downloaded.empty:
                data = downloaded.sort_index()
                break
            attempts += 1
        except Exception as e:
            print(f"Error downloading: {e}")
            attempts += 1

    return data
