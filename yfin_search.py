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
        if 'quotes' not in raw_results or not raw_results['quotes']:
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
    attempts = 0
    max_tries = 3
    success = False
    ticker_list = [ticker["symbol"] for ticker in tickers]
    while attempts < max_tries and not success:
        try:
            data = yf.download(ticker_list, start=start_date, end=end_date, interval="1d")
            if data.empty:
                attempts = attempts + 1
                continue
            success = True 
        except Exception as e:
            print(f"Error downloading")
            attempts += 1    
    
    # symbol_map = {
    #             d["symbol"]: d["description"]
    #             for d in tickers   # your list of dicts
    #         }
    # data.columns = data.columns.map(
    #             lambda col: (col[0], symbol_map.get(col[1], col[1]))
    #                 )
    return data    
