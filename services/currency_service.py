"""Currency service for multi-currency support"""
from datetime import datetime
from models.currency import CURRENCY_RATES, CURRENCY_SYMBOLS


class CurrencyService:
    """Service for currency conversion operations"""

    def convert(self, amount: float, from_currency: str, to_currency: str) -> dict:
        """Convert between currencies"""
        if from_currency not in CURRENCY_RATES or to_currency not in CURRENCY_RATES:
            return {'success': False, 'error': 'Invalid currency code'}

        if amount <= 0:
            return {'success': False, 'error': 'Amount must be greater than zero'}

        # Convert to INR first, then to target currency
        amount_in_inr = amount * CURRENCY_RATES[from_currency]
        converted_amount = amount_in_inr / CURRENCY_RATES[to_currency]

        return {
            'success': True,
            'original': {
                'amount': amount,
                'currency': from_currency,
                'symbol': CURRENCY_SYMBOLS.get(from_currency, '')
            },
            'converted': {
                'amount': round(converted_amount, 2),
                'currency': to_currency,
                'symbol': CURRENCY_SYMBOLS.get(to_currency, '')
            },
            'rate': CURRENCY_RATES[from_currency] / CURRENCY_RATES[to_currency]
        }

    def get_rates(self) -> dict:
        """Get all currency rates"""
        return {
            'rates': CURRENCY_RATES,
            'symbols': CURRENCY_SYMBOLS,
            'base_currency': 'INR',
            'last_updated': datetime.now().isoformat()
        }
