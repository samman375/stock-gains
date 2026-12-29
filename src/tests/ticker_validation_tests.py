import logging
import unittest
from unittest.mock import MagicMock, patch

import psycopg2
from prompt_toolkit.document import Document
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.validation import ValidationError

from commands.buy import buyInvestment
from commands.dividend import dividend
from commands.portfolio_value import portfolioValue
from commands.rebalance_suggestions import rebalanceSuggestions
from commands.sell import sellInvestment
from db.crud import checkIfTickerExists
import db.queries as q
from fetchers.yfinance_fetcher import (
    getTickerPrice,
    getYfinanceTickerData,
    hasValidTickerData,
    isValidYfinanceTicker,
)
import utils.input_validation as v


class TestTickerValidationAndErrorHandling(unittest.TestCase):

    def testCheckIfTickerExistsUsesConnectionContext(self):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        mock_cursor.fetchone.return_value = (True,)
        self.assertTrue(checkIfTickerExists(mock_conn, 'AAPL'))
        mock_cursor.execute.assert_called_once_with(q.tickerExistsQuery(), ('AAPL',))

        mock_cursor.fetchone.return_value = (False,)
        self.assertFalse(checkIfTickerExists(mock_conn, 'FAKE'))

        mock_cursor.fetchone.return_value = None
        self.assertFalse(checkIfTickerExists(mock_conn, 'FAKE'))

    def testCheckIfTickerExistsHandlesDatabaseError(self):
        mock_conn = MagicMock()
        mock_conn.__enter__.side_effect = psycopg2.Error('connection lost')
        self.assertFalse(checkIfTickerExists(mock_conn, 'AAPL'))

    def testGetTickerPriceAndHasValidTickerData(self):
        self.assertEqual(getTickerPrice({'ask': 150.5, 'previousClose': 149.0}), 150.5)
        self.assertEqual(getTickerPrice({'ask': 0, 'previousClose': 149.0}), 149.0)
        self.assertEqual(getTickerPrice({'regularMarketPrice': 48500.0}), 48500.0)
        self.assertIsNone(getTickerPrice({'trailingPegRatio': None}))
        self.assertIsNone(getTickerPrice({}))
        self.assertIsNone(getTickerPrice(None))

        self.assertTrue(hasValidTickerData({'quoteType': 'EQUITY', 'ask': 100.0}))
        self.assertTrue(hasValidTickerData({'shortName': 'Gold', 'previousClose': 3500.0}))
        self.assertFalse(hasValidTickerData({'trailingPegRatio': None}))
        self.assertFalse(hasValidTickerData({'quoteType': 'EQUITY'}))
        self.assertFalse(hasValidTickerData({}))
        self.assertFalse(hasValidTickerData(None))

    @patch('fetchers.yfinance_fetcher.yf.Ticker')
    def testIsValidYfinanceTicker(self, mock_yf_ticker):
        yf_logger = logging.getLogger('yfinance')
        original_level = yf_logger.level

        # Empty or whitespace inputs should fail without calling yfinance
        self.assertFalse(isValidYfinanceTicker(''))
        self.assertFalse(isValidYfinanceTicker('   '))
        self.assertFalse(isValidYfinanceTicker('BAD TICKER'))
        mock_yf_ticker.assert_not_called()

        # Valid ticker info
        mock_yf_ticker.return_value.info = {'quoteType': 'EQUITY', 'previousClose': 200.0}
        self.assertTrue(isValidYfinanceTicker(' aapl '))
        mock_yf_ticker.assert_called_once_with('AAPL')
        self.assertEqual(yf_logger.level, original_level)

        # Invalid ticker returning 404 stub dict
        mock_yf_ticker.return_value.info = {'trailingPegRatio': None}
        self.assertFalse(isValidYfinanceTicker('INVALID999'))
        self.assertEqual(yf_logger.level, original_level)

        # Exception raised by yfinance
        type(mock_yf_ticker.return_value).info = property(
            lambda _self: (_ for _ in ()).throw(RuntimeError('network error'))
        )
        self.assertFalse(isValidYfinanceTicker('ERROR'))
        self.assertEqual(yf_logger.level, original_level)

    @patch('utils.input_validation.isValidYfinanceTicker')
    @patch('utils.input_validation.checkIfTickerExists')
    def testTickerValidatorNormalizesAndShortCircuits(self, mock_exists, mock_yf_valid):
        mock_conn = MagicMock()
        validator = v.TickerValidator(mock_conn)

        with self.assertRaises(ValidationError):
            validator.validate(Document(''))
        with self.assertRaises(ValidationError):
            validator.validate(Document('   '))

        # Existing DB ticker short-circuits yfinance lookup
        mock_exists.return_value = True
        validator.validate(Document(' aapl '))
        mock_exists.assert_called_once_with(mock_conn, 'AAPL')
        mock_yf_valid.assert_not_called()

        # New valid ticker falls back to yfinance
        mock_exists.return_value = False
        mock_yf_valid.return_value = True
        validator.validate(Document('msft'))
        mock_yf_valid.assert_called_once_with('MSFT')

        # Invalid ticker raises ValidationError
        mock_yf_valid.return_value = False
        with self.assertRaises(ValidationError) as ctx:
            validator.validate(Document('NOTREAL'))
        self.assertIn('NOTREAL', ctx.exception.message)

    def testActivePositionTickerValidatorRejectsEmptyAndUnknown(self):
        validator = v.ActivePositionTickerValidator(['AAPL', 'IVV.AX'])

        validator.validate(Document('AAPL'))
        validator.validate(Document(' ivv.ax '))

        with self.assertRaises(ValidationError):
            validator.validate(Document(''))
        with self.assertRaises(ValidationError):
            validator.validate(Document('   '))
        with self.assertRaises(ValidationError):
            validator.validate(Document('MSFT'))

    @patch('fetchers.yfinance_fetcher.getSetting', return_value='false')
    @patch('fetchers.yfinance_fetcher.yf.Tickers')
    def testGetYfinanceTickerDataSkipsInvalidAndFailedTickers(self, mock_yf_tickers, _mock_setting):
        mock_conn = MagicMock()

        valid_obj = MagicMock()
        valid_obj.info = {
            'quoteType': 'EQUITY',
            'ask': 150.0,
            'previousClose': 149.0,
            'longName': 'Apple Inc.',
            'shortName': 'Apple',
            'currency': 'USD',
        }

        invalid_stub_obj = MagicMock()
        invalid_stub_obj.info = {'trailingPegRatio': None}

        broken_obj = MagicMock()
        type(broken_obj).info = property(
            lambda _self: (_ for _ in ()).throw(RuntimeError('HTTP 500'))
        )

        mock_yf_tickers.return_value.tickers = {
            'AAPL': valid_obj,
            'FAKE123': invalid_stub_obj,
            'BROKEN': broken_obj,
        }

        result = getYfinanceTickerData(mock_conn, ['AAPL', 'FAKE123', 'BROKEN', 'MISSING'])
        self.assertEqual(list(result.keys()), ['AAPL'])
        self.assertEqual(result['AAPL']['price'], 150.0)
        self.assertEqual(result['AAPL']['fullName'], 'Apple Inc.')

    @patch('fetchers.yfinance_fetcher.getSetting', return_value='false')
    @patch('fetchers.yfinance_fetcher.makeTickerString', return_value='')
    @patch('fetchers.yfinance_fetcher.yf.Tickers')
    def testGetYfinanceTickerDataHandlesEmptyTickers(self, mock_yf_tickers, _mock_str, _mock_setting):
        result = getYfinanceTickerData(MagicMock(), [])
        self.assertEqual(result, {})
        mock_yf_tickers.assert_not_called()

    @patch('commands.buy.prompt')
    @patch('commands.buy.insertNewInvestmentHistory')
    @patch('commands.buy.getDistinctTickers', return_value=['AAPL'])
    def testBuyCommandUsesTickerValidatorOnSubmitOnly(self, _mock_tickers, mock_insert, mock_prompt):
        mock_prompt.side_effect = [' aapl ', '150.0', '10', '5.0', '2024-01-15']
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        buyInvestment(mock_conn, KeyBindings())

        first_call_kwargs = mock_prompt.call_args_list[0].kwargs
        self.assertIsInstance(first_call_kwargs['validator'], v.TickerValidator)
        self.assertFalse(first_call_kwargs['validate_while_typing'])
        mock_insert.assert_called_once_with(mock_cursor, 'AAPL', 150.0, 10.0, 5.0, '2024-01-15', 'BUY')

    @patch('commands.sell.prompt')
    @patch('commands.sell.insertNewInvestmentHistory')
    @patch('commands.sell.getDistinctTickersWithPositions', return_value=['AAPL'])
    def testSellCommandUsesActiveValidatorOnSubmitOnly(self, _mock_tickers, mock_insert, mock_prompt):
        mock_prompt.side_effect = [' aapl ', '160.0', '5', '5.0', '2024-02-15']
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        sellInvestment(mock_conn, KeyBindings())

        first_call_kwargs = mock_prompt.call_args_list[0].kwargs
        self.assertIsInstance(first_call_kwargs['validator'], v.ActivePositionTickerValidator)
        self.assertFalse(first_call_kwargs['validate_while_typing'])
        mock_insert.assert_called_once_with(mock_cursor, 'AAPL', 160.0, 5.0, 5.0, '2024-02-15', 'SELL')

    @patch('commands.dividend.prompt')
    @patch('commands.dividend.recordDividend')
    @patch('commands.dividend.getDistinctTickersWithPositions', return_value=['AAPL'])
    def testDividendCommandUsesActiveValidatorOnSubmitOnly(self, _mock_tickers, mock_record, mock_prompt):
        mock_prompt.side_effect = [' aapl ', '25.0', '2024-03-15']
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value.__enter__.return_value = mock_cursor

        dividend(mock_conn, KeyBindings())

        first_call_kwargs = mock_prompt.call_args_list[0].kwargs
        self.assertIsInstance(first_call_kwargs['validator'], v.ActivePositionTickerValidator)
        self.assertFalse(first_call_kwargs['validate_while_typing'])
        mock_record.assert_called_once_with(mock_cursor, 'AAPL', 25.0, '2024-03-15')

    @patch('commands.portfolio_value.getYfinanceTickerData', return_value={})
    @patch('commands.portfolio_value.getDistinctTickers', return_value=['INVALID999'])
    def testPortfolioValueDoesNotCrashWhenAllTickersSkipped(self, _mock_tickers, _mock_data):
        portfolioValue(MagicMock(), fullOutput=False)
        portfolioValue(MagicMock(), fullOutput=True)

    @patch('commands.rebalance_suggestions.getYfinanceTickerData', return_value={})
    @patch('commands.rebalance_suggestions.printPortfolioBalance')
    @patch('commands.rebalance_suggestions.i.getBoolInput', side_effect=[False, False, False])
    @patch('commands.rebalance_suggestions.getTargetBalance', return_value=[(['INVALID999'], 100.0)])
    def testRebalanceSuggestionsHandlesUnavailableTickerData(self, _mock_tb, _mock_bool, _mock_print, _mock_data):
        rebalanceSuggestions(MagicMock(), KeyBindings())


if __name__ == '__main__':
    unittest.main()
