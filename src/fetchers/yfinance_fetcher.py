import json
import logging
import yfinance as yf

from utils.yfinance_utils import makeTickerString
from db.crud import getSetting
from utils.constants.defaults import getDefaultSetting

def _isPositiveNumber(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0

def hasValidTickerData(tickerInfo):
    """
    Checks whether a yfinance info dictionary contains valid market data for a ticker.

    Params:
    - tickerInfo: object with ticker information from yfinance
    """
    if not isinstance(tickerInfo, dict) or not tickerInfo:
        return False

    hasPrice = getTickerPrice(tickerInfo) is not None
    hasIdentity = any(
        tickerInfo.get(field) for field in ('quoteType', 'longName', 'shortName', 'symbol')
    )
    return hasPrice and hasIdentity

def isValidYfinanceTicker(ticker: str):
    """
    Check if ticker is valid in yfinance

    Params:
    - ticker: ticker to check
    """
    if not isinstance(ticker, str):
        return False

    cleanedTicker = ticker.strip().upper()
    if not cleanedTicker or any(ch.isspace() for ch in cleanedTicker):
        return False

    yfLogger = logging.getLogger('yfinance')
    previousLevel = yfLogger.level
    yfLogger.setLevel(logging.CRITICAL)
    try:
        tickerInfo = yf.Ticker(cleanedTicker).info
        return hasValidTickerData(tickerInfo)
    except Exception:
        return False
    finally:
        yfLogger.setLevel(previousLevel)

def getTickerPrice(tickerInfo):
    """
    Get price from ticker info dictionary

    Params:
    - tickerInfo: object with ticker information from yfinance
    """
    if not isinstance(tickerInfo, dict):
        return None

    for field in ('ask', 'previousClose', 'regularMarketPrice', 'regularMarketPreviousClose'):
        value = tickerInfo.get(field, None)
        if _isPositiveNumber(value):
            return value
    return None
    
def getBeta(tickerInfo):
    """
    Get beta from ticker info dictionary

    Params:
    - tickerInfo: object with ticker information from yfinance
    """
    beta = tickerInfo.get('beta', None)
    beta3Yr = tickerInfo.get('beta3Year', None)

    if beta is not None:
        return beta
    elif beta3Yr is not None:
        return beta3Yr
    else:
        return None

def getYfinanceTickerData(conn, tickers):
    """
    Get data for tickers from Yahoo Finance API
    
    Params:
    - conn: connection to database
    - tickers: list of tickers

    Returns:
    - data: dictionary with ticker to information_dictionary key value mappings
    eg. {'IVV.AX': {'price': 100, 'volume': 10000, ...}, ...}
    """
    debug = getSetting(conn, 'debug_mode', getDefaultSetting('debug_mode')).lower() == 'true'
    
    tickersStr = makeTickerString(conn, tickers)
    if not tickersStr:
        return {}

    try:
        tickerData = yf.Tickers(tickersStr)
    except Exception as e:
        print(f"Error: Failed to fetch ticker data from Yahoo Finance: {e}")
        return {}

    data = {}
    for ticker in tickersStr.split():
        tickerObj = tickerData.tickers.get(ticker) or tickerData.tickers.get(ticker.upper())
        if tickerObj is None:
            print(f"Warning: Could not find ticker '{ticker}' in Yahoo Finance response. Skipping.")
            continue

        try:
            tickerInfo = tickerObj.info
        except Exception as e:
            print(f"Warning: Failed to fetch data for ticker '{ticker}': {e}. Skipping.")
            continue

        if debug:
            print(json.dumps(tickerInfo, indent=2, sort_keys=True))

        if not hasValidTickerData(tickerInfo):
            print(f"Warning: Invalid or unavailable ticker '{ticker}'. Skipping.")
            continue

        data[ticker] = {
            'ticker': ticker,
            'price': getTickerPrice(tickerInfo),
            'fullName': tickerInfo.get('longName', None),
            'shortName': tickerInfo.get('shortName', None),
            'currency': tickerInfo.get('currency', None),
            'fullExchangeName': tickerInfo.get('fullExchangeName', None),
            'quoteType': tickerInfo.get('quoteType', None),
            'marketState': tickerInfo.get('marketState', None),
            'yield': tickerInfo.get('yield', 0),
            'peRatio': tickerInfo.get('trailingPE', None),
            'priceToBook': tickerInfo.get('priceToBook', None),
            'eps': tickerInfo.get('epsTrailingTwelveMonths', None),
            'volume': tickerInfo.get('volume', None),
            'beta': getBeta(tickerInfo),
            'ytdReturn': tickerInfo.get('ytdReturn', None),
            'threeYrReturn': tickerInfo.get('threeYearAverageReturn', None),
            'fiveYrReturn': tickerInfo.get('fiveYearAverageReturn', None),
            'fiftyTwoWkLow': tickerInfo.get('fiftyTwoWeekLow', None),
            'fiftyTwoWkHigh': tickerInfo.get('fiftyTwoWeekHigh', None),
            'fiftyDayAvg': tickerInfo.get('fiftyDayAverage', None),
            'regularMarketPrice': tickerInfo.get('regularMarketPrice', None),
            'regularMarketPreviousClose': tickerInfo.get('regularMarketPreviousClose', None),
            'twoHundredDayAvg': tickerInfo.get('twoHundredDayAverage', None),
            'fiftyTwoWeekChangePercent': tickerInfo.get('fiftyTwoWeekChangePercent', None),
            'fiftyTwoWeekLowChangePercent': tickerInfo.get('fiftyTwoWeekLowChangePercent', None),
            'fiftyTwoWeekHighChangePercent': tickerInfo.get('fiftyTwoWeekHighChangePercent', None),
            'twoHundredDayAverageChangePercent': tickerInfo.get('twoHundredDayAverageChangePercent', None)
        }

    return data
