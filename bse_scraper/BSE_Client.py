import json
import datetime
from curl_cffi import requests
import math
import time
import pandas as pd
from urllib.parse import urlencode, quote_plus
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, ALL_COMPLETED, as_completed, wait
import random
from bs4 import BeautifulSoup, Tag
from bse_scraper.bsescraper.configs.constants import HOME_URL, HISTORICAL_DATA_URL, SEARCH_URL,BROWSER_IMPERSONATION, user_agents, keep_cols, delay_range
from bse_scraper.bsescraper.utils.logger import get_logger
from bse_scraper.bsescraper.utils.transformer import build_full_panel_with_ids

logging = get_logger(__name__)

def get_headers():
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "en-US,en;q=0.6",
        "Connection": "keep-alive",
        "Host": "api.bseindia.com",
        "Origin": "https://www.bseindia.com",
        "Referer": "https://www.bseindia.com/",
        "Sec-Ch-Ua": '"Brave";v="137", "Chromium";v="137", "Not/A)Brand";v="24"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
        "Sec-Gpc": "1",
        "User-Agent": random.choice(user_agents),
    }

def get_headers_scrip(params):
    query_string = urlencode(params)
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "en-US,en;q=0.5",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Priority": "u=0, i",
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none",  # Changed from cross-site to none for initial GET
        "sec-fetch-user": "?1",
        "sec-gpc": "1",
        "Upgrade-Insecure-Requests": "1",
        "User-Agent": random.choice(user_agents)
    }

def get_headers_submit(params):
    query_string = urlencode(params)
    return {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "en-US,en;q=0.5",
        "Cache-Control": "no-cache",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.bseindia.com",
        "pragma": "no-cache",
        "priority": "u=0, i",
        "referer": f"{HISTORICAL_DATA_URL}?{query_string}",
        "sec-ch-ua": '"Brave";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "same-origin",
        "sec-fetch-user": "?1",
        "sec-gpc": "1",
        "upgrade-insecure-requests": "1",
        "user-agent": random.choice(user_agents)
    }

def add_delay():
    """Add random delay to avoid rate limiting."""
    delay = random.uniform(*delay_range)
    time.sleep(delay)


class bse_scraper():

    def __init__(self):       
        self.impersonate_browser = random.choice(BROWSER_IMPERSONATION)
        self.session = requests.Session(impersonate=self.impersonate_browser)
        self.session.headers.update(get_headers())
        self.max_retries = 3
        self.cookies = None

    def fetch_cookies(self):
        """Fetch initial cookies and bypass Cloudflare if needed."""
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                response = self.session.get(HOME_URL, timeout=30)
                logging.info(f"Cookie fetch attempt {attempt + 1}: Status {response.status_code}")
            
                if response.status_code == 403:
                    logging.warning("Cloudflare challenge detected. Waiting...")
                    soup = BeautifulSoup(response.text, 'html.parser')
                    challenge_form = soup.find('form', {'id': 'challenge-form'})
                    if challenge_form:
                        time.sleep(5)
                        response = self.session.get(HOME_URL, timeout=30)
                
                if response.status_code == 200:
                    self.cookies = self.session.cookies.get_dict()
                    logging.info("Successfully fetched cookies")
                    return self.cookies
                else:
                    logging.warning(f"Attempt {attempt + 1} failed with status {response.status_code}")
                    if attempt < max_attempts - 1:
                        time.sleep(5)
                        
            except Exception as e:
                logging.error(f"Cookie fetch attempt {attempt + 1} error: {str(e)}")
                if attempt < max_attempts - 1:
                    time.sleep(5)
                    
        raise ValueError("Failed to initialize session after all attempts")

    def fetch_search_results(self, search_term: str, equity_only: bool = False):

        def extract_name(tag):
            name = []
            for child in tag.children:
                if isinstance(child, Tag) and child.name == 'br':
                    break
                name.append(child.get_text(strip=True) if isinstance(child, Tag) else child.strip())
            return ' '.join(filter(None, name))
        
        params = {"Type": "EQ",
                  "text": search_term,
                  "flag": "site"}
        suggestions = []
        try:
            add_delay()
            
            response = self.session.get(SEARCH_URL, params=params, timeout=30)
            
            if response.status_code == 200:
                try:
                    soup = BeautifulSoup(response.text, "html.parser")
                    results = soup.select("li[class*='quotemenu']")
                    
                    for li in results:
                        anchor = li.find("a")
                        if not anchor:
                            continue

                        full_name = extract_name(anchor)
                        
                        span = anchor.find("span")
                        short_name = ""
                        if span:
                            # Get the full span text first
                            span_text = span.get_text(separator=" ", strip=True)
                            parts = span_text.split()
                            
                            # Extract ISIN and scrip code
                            isin = next((x for x in parts if x.startswith("INE") or x.startswith("IN9")), None)
                            scrip_code = next((x for x in parts if x.isdigit() and len(x) >= 6), None)
                            short_name = span_text
                            if isin:
                                short_name = short_name.replace(isin, "")
                            if scrip_code:
                                short_name = short_name.replace(scrip_code, "")    
                            short_name = "".join(short_name.split())
                        else:
                            isin = scrip_code = None

                        if not scrip_code:
                            continue

                        co_dict = {
                            "description": full_name,
                            "isin": isin,
                            "id": scrip_code,
                            "short_name": short_name if short_name.strip() else (full_name.split()[0] if full_name else "")
                        }
                        suggestions.append(co_dict)
                    return suggestions

                except ValueError as ve:
                    logging.exception("structure of response error: %s", ve)
                    raise
            
            elif response.status_code == 403:
                logging.warning("Access forbidden. Updating cookies and retrying...")

            else:
                logging.error(
                    "Failed fetch. URL: %s | Status: %s | Response: %s",
                    SEARCH_URL, response.status_code, response.text
                )
        except Exception as e:
            print(f"Error with search URL {SEARCH_URL}: {e}")
        return []
        
    def request_data(self, scrip_dict, start_date, end_date):
        """
        Fetch historical data for a given scrip between specified dates.
        
        Args:
            scrip_dict: Dictionary containing scrip info with keys 'id', 'description', 'short_name'
            start_date: Start date in format 'YYYY-MM-DD'
            end_date: End date in format 'YYYY-MM-DD'
        
        Returns:
            pandas.DataFrame: Historical price data
        """
        if not self.cookies:
            self.cookies = self.fetch_cookies()
        
        scrip_url = HISTORICAL_DATA_URL
        params = {
            "expandable": "7",
            "scripcode": scrip_dict["id"],
            "flag": "sp",
            "Submit": "G"
        }
        
        # Create a dedicated session for this request (important for threading)
        # Each thread needs its own session to avoid conflicts
        impersonate_browser = random.choice(BROWSER_IMPERSONATION)
        thread_session = requests.Session(impersonate=impersonate_browser)
        
        for attempt in range(self.max_retries):
            try:
                add_delay()
                
                query_string = urlencode(params)
                full_url = f"{scrip_url}?{query_string}"
                
                logging.info(f"GET URL: {full_url}")
                thread_session.headers.update(get_headers_scrip(params))
                thread_session.cookies.update(self.cookies)
                
                logging.info(f"Fetching data for {scrip_dict.get('description', 'Unknown')} (ID: {scrip_dict['id']}) - Attempt {attempt + 1}")
                
                # Step 1: GET request to scrip page
                get_response = thread_session.get(full_url, timeout=30, allow_redirects=True)
                
                logging.info(f"GET Response Status: {get_response.status_code}")

                if get_response.status_code != 200:
                    logging.warning(f"GET failed with status {get_response.status_code}")
                    if get_response.status_code == 403:
                        self.cookies = self.fetch_cookies()
                    continue

                logging.info("Status code 200: Scrip page response received.")
                
                # Extract payloads from initial GET
                get_soup = BeautifulSoup(get_response.text, "html.parser")
                viewstate = get_soup.select_one('input[name="__VIEWSTATE"]')
                eventvalidation = get_soup.select_one('input[name="__EVENTVALIDATION"]')
                viewstategenerator = get_soup.select_one('input[name="__VIEWSTATEGENERATOR"]')
                
                if not all([viewstate, eventvalidation, viewstategenerator]):
                    logging.error("Failed to extract required form fields")
                    continue
                
                viewstate_val = viewstate['value']
                eventvalidation_val = eventvalidation['value']
                viewstategenerator_val = viewstategenerator['value']
                
                logging.info(f"Extracted VIEWSTATEGENERATOR: {viewstategenerator_val}")
                
                # Parse and format dates
                start_date_obj = datetime.strptime(start_date, "%Y-%m-%d")
                end_date_obj = datetime.strptime(end_date, "%Y-%m-%d")
                
                bse_start_date = start_date_obj.strftime("%d/%m/%Y")
                bse_end_date = end_date_obj.strftime("%d/%m/%Y")
                
                # Current timestamp - US format
                import platform
                if platform.system() == "Windows":
                    current_timestamp = datetime.now().strftime("%#m/%#d/%Y 00:00:00")
                else:
                    current_timestamp = datetime.now().strftime("%-m/%-d/%Y 00:00:00")
                
                logging.info(f"Date range: {bse_start_date} to {bse_end_date}")
                
                company_name = scrip_dict.get('description', 'Unknown')
                short_name = scrip_dict.get('short_name', company_name.split()[0] if company_name else str(scrip_dict["id"]))
                
                logging.info(f"Company: {company_name}, Short: {short_name}")
                
                # Step 2: POST Submit request
                logging.info("Initiating POST Submit request.")
                thread_session.headers.update(get_headers_submit(params))
                
                submit_payload = {
                    "__EVENTTARGET": "",
                    "__EVENTARGUMENT": "",
                    "__VIEWSTATE": viewstate_val,
                    "__VIEWSTATEGENERATOR": viewstategenerator_val,
                    "__VIEWSTATEENCRYPTED": "",
                    "__EVENTVALIDATION": eventvalidation_val,
                    
                    "ctl00$ContentPlaceHolder1$hdnCode": str(scrip_dict["id"]),
                    "ctl00$ContentPlaceHolder1$DDate": "",
                    "ctl00$ContentPlaceHolder1$hidDMY": "D",
                    "ctl00$ContentPlaceHolder1$hdflag": "0",
                    "ctl00$ContentPlaceHolder1$hidCurrentDate": current_timestamp,
                    "ctl00$ContentPlaceHolder1$hidYear": "",
                    "ctl00$ContentPlaceHolder1$hidFromDate": bse_start_date,
                    "ctl00$ContentPlaceHolder1$hidToDate": bse_end_date,
                    "ctl00$ContentPlaceHolder1$hidOldDMY": "",
                    "ctl00$ContentPlaceHolder1$hiddenScripCode": str(scrip_dict["id"]),
                    "ctl00$ContentPlaceHolder1$hidCompanyVal": short_name,
                    
                    "ctl00$ContentPlaceHolder1$ddlsetllementcal": "0",
                    "ctl00$ContentPlaceHolder1$Hidden1": "",
                    
                    "ctl00$ContentPlaceHolder1$smartSearch": short_name,
                    "ctl00$ContentPlaceHolder1$scripname": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden4": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_TO": short_name,
                    "ctl00$ContentPlaceHolder1$scriptnameTO": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden2": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_mf": short_name,
                    "ctl00$ContentPlaceHolder1$scriptnamemf": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden3": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_Debt": short_name,
                    "ctl00$ContentPlaceHolder1$ScriptnameDebt": company_name,
                    
                    "ctl00$ContentPlaceHolder1$DMY": "rdbDaily",
                    "ctl00$ContentPlaceHolder1$txtFromDate": bse_start_date,
                    "ctl00$ContentPlaceHolder1$txtToDate": bse_end_date,
                    "ctl00$ContentPlaceHolder1$btnSubmit": "Submit"
                }
                
                submit_response = thread_session.post(full_url, data=submit_payload, timeout=60, allow_redirects=True)
                
                logging.info(f"Submit POST Status: {submit_response.status_code}")

                if submit_response.status_code != 200:
                    logging.warning(f"Submit POST failed with status {submit_response.status_code}")
                    continue
                
                # Step 3: Extract payloads for Download request
                post_soup = BeautifulSoup(submit_response.text, "html.parser")
                viewstate = post_soup.select_one('input[name="__VIEWSTATE"]')
                eventvalidation = post_soup.select_one('input[name="__EVENTVALIDATION"]')
                viewstategenerator = post_soup.select_one('input[name="__VIEWSTATEGENERATOR"]')
                
                if not all([viewstate, eventvalidation, viewstategenerator]):
                    logging.error("Failed to extract form fields after Submit")
                    continue
                
                viewstate_val = viewstate['value']
                eventvalidation_val = eventvalidation['value']
                viewstategenerator_val = viewstategenerator['value']
                
                logging.info(f"Updated VIEWSTATEGENERATOR: {viewstategenerator_val}")
                
                # Step 4: POST Download request
                download_payload = {
                    "__EVENTTARGET": "ctl00$ContentPlaceHolder1$btnDownload1",
                    "__EVENTARGUMENT": "",
                    "__VIEWSTATE": viewstate_val,
                    "__VIEWSTATEGENERATOR": viewstategenerator_val,
                    "__VIEWSTATEENCRYPTED": "",
                    "__EVENTVALIDATION": eventvalidation_val,
                    
                    "ctl00$ContentPlaceHolder1$hdnCode": str(scrip_dict["id"]),
                    "ctl00$ContentPlaceHolder1$DDate": "",
                    "ctl00$ContentPlaceHolder1$hidDMY": "D",
                    "ctl00$ContentPlaceHolder1$hdflag": "0",
                    "ctl00$ContentPlaceHolder1$hidCurrentDate": current_timestamp,
                    "ctl00$ContentPlaceHolder1$hidYear": "",
                    "ctl00$ContentPlaceHolder1$hidFromDate": bse_start_date,
                    "ctl00$ContentPlaceHolder1$hidToDate": bse_end_date,
                    "ctl00$ContentPlaceHolder1$hidOldDMY": "",
                    "ctl00$ContentPlaceHolder1$hiddenScripCode": str(scrip_dict["id"]),
                    "ctl00$ContentPlaceHolder1$hidCompanyVal": short_name,
                    
                    "ctl00$ContentPlaceHolder1$ddlsetllementcal": "0",
                    "ctl00$ContentPlaceHolder1$Hidden1": "",
                    
                    "ctl00$ContentPlaceHolder1$smartSearch": short_name,
                    "ctl00$ContentPlaceHolder1$scripname": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden4": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_TO": short_name,
                    "ctl00$ContentPlaceHolder1$scriptnameTO": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden2": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_mf": short_name,
                    "ctl00$ContentPlaceHolder1$scriptnamemf": company_name,
                    "ctl00$ContentPlaceHolder1$Hidden3": short_name,
                    "ctl00$ContentPlaceHolder1$smartSearch_Debt": short_name,
                    "ctl00$ContentPlaceHolder1$ScriptnameDebt": company_name,
                    
                    "ctl00$ContentPlaceHolder1$DMY": "rdbDaily",
                    "ctl00$ContentPlaceHolder1$txtFromDate": bse_start_date,
                    "ctl00$ContentPlaceHolder1$txtToDate": bse_end_date,
                }
                
                logging.info("Submitting POST Download request...")
                download_response = thread_session.post(full_url, data=download_payload, timeout=60, allow_redirects=True)
                
                logging.info(f"Download POST Status: {download_response.status_code}")
                logging.info(f"Download URL: {download_response.url}")

                if download_response.status_code == 200:
                    content_type = download_response.headers.get('content-type', '').lower()
                    content_disposition = download_response.headers.get('content-disposition', '')
                    
                    logging.info(f"Content-Type: {content_type}")
                    logging.info(f"Content-Disposition: {content_disposition}")
                    
                    if 'excel' in content_type or 'csv' in content_disposition:
                        logging.info("✅ Received CSV data response")
                        
                        try:
                            from io import StringIO
                            csv_data = StringIO(download_response.text)
                            
                            df = pd.read_csv(csv_data, parse_dates=['Date'], dayfirst=True)
                            
                            if len(df) > 0:
                                logging.info(f"✅ Successfully parsed CSV with {len(df)} rows")
                                
                                df.columns = df.columns.str.strip()
                                
                                if 'Date' in df.columns:
                                    df['Date'] = pd.to_datetime(df['Date'], dayfirst=True, errors='coerce')
                                    df = df[(df['Date'] >= start_date_obj) & (df['Date'] <= end_date_obj)]
                                    df = df.sort_values('Date')
                                
                                numeric_cols = ['Open', 'High', 'Low', 'Close', 'Last', 'Prevclose', 'Volume', 'Turnover']
                                for col in numeric_cols:
                                    if col in df.columns:
                                        df[col] = df[col].astype(str).str.replace(',', '').str.replace('-', '0')
                                        df[col] = pd.to_numeric(df[col], errors='coerce')
                                
                                df['Symbol'] = scrip_dict.get('description', 'Unknown')
                                df['ScripCode'] = scrip_dict['id']
                                df = df.dropna(how='all')
                                
                                logging.info(f"✅ Final dataset: {len(df)} rows")
                                
                                # Close thread session before returning
                                thread_session.close()
                                return df
                                
                        except Exception as csv_error:
                            logging.error(f"Error parsing CSV: {str(csv_error)}")
                            with open(f"debug_csv_{scrip_dict['id']}.txt", "w", encoding="utf-8") as f:
                                f.write(download_response.text[:5000])
                    
                    else:
                        logging.warning("Response is not CSV")
                        logging.info(f"Response preview: {download_response.text[:500]}")
                
                elif download_response.status_code == 404:
                    logging.error(f"404 Error - redirected to: {download_response.url}")
                    
                else:
                    logging.warning(f"Download failed with status {download_response.status_code}")
                    if download_response.status_code == 403:
                        self.cookies = self.fetch_cookies()
            
            except Exception as e:
                logging.error(f"Attempt {attempt + 1} error: {str(e)}")
                import traceback
                logging.error(traceback.format_exc())
                if attempt < self.max_retries - 1:
                    logging.info("Retrying after delay...")
                    time.sleep(5)
                else:
                    # Close session before raising
                    thread_session.close()
                    raise
        
        # Close session if all attempts fail
        thread_session.close()
        logging.error("Failed after all attempts")
        return None

    def threaded_request(self, list_dict: list[dict], start_date: str, end_date: str) -> pd.DataFrame:
        result = []
        with ThreadPoolExecutor(max_workers=5) as executor:
            future_to_url = {
                executor.submit(self.request_data, scrip_dict, start_date, end_date): scrip_dict 
                for scrip_dict in list_dict
            }
            wait(future_to_url, return_when=ALL_COMPLETED)
            for future in as_completed(future_to_url):
                data = future_to_url[future]
                try:
                    df = future.result()
                    result.append(df)
                    
                except Exception as exc:
                    logging.error('%r generated an exception: %s. Please try again later.' % (data, exc))
                    # Don't raise, just log and continue
        dfs = [df for df in result if isinstance(df, pd.DataFrame)]
        return dfs
    
    def transform(self, raw):
        return build_full_panel_with_ids(raw)
    

# start_date = "2025-01-23"
# end_date = "2025-06-23"

# instance = bse_scraper()
# dict_ = instance.fetch_search_results("adani")
# print("Search Done")
# print(dict_)
# df = instance.threaded_request(dict_, start_date, end_date)
# df = instance.transform(df)

# df.to_excel("bse.xlsx")